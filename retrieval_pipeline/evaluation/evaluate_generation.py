import json
import time
from pathlib import Path
from collections import Counter

from retrieval_pipeline.src.retrieval_service import RetrievalService
from retrieval_pipeline.src.llm.generation_service import GenerationService


ROOT_DIR = Path(__file__).resolve().parents[2]

TEST_CASES_PATH = (
    ROOT_DIR / "retrieval_pipeline" / "evaluation" / "chatbot_queries.json"
)

RESULTS_PATH = (
    ROOT_DIR / "retrieval_pipeline" / "evaluation"
    / "generation_evaluation_results.json"
)

REQUEST_INTERVAL_SECONDS = 13

MAX_ATTEMPTS = 3
RATE_LIMIT_RETRY_SECONDS = 60
SERVICE_UNAVAILABLE_RETRY_SECONDS = 5

ERROR_STATUSES = {"api_error", "evaluation_error"}


class RequestRateLimiter:

    def __init__(self, interval_seconds):
        self.interval_seconds = interval_seconds
        self.last_request_time = None

    def wait(self):
        if self.last_request_time is None:
            return

        elapsed = time.monotonic() - self.last_request_time
        remaining = self.interval_seconds - elapsed

        if remaining > 0:
            print(
                f"Rate limit protection: "
                f"waiting {remaining:.1f} seconds..."
            )
            time.sleep(remaining)

    def mark_request(self):
        self.last_request_time = time.monotonic()


def load_test_cases():
    with open(TEST_CASES_PATH, "r", encoding="utf-8") as file:
        return json.load(file)["test_cases"]


def load_existing_results(test_cases):
    """Load previous results and retain only current test-case IDs."""

    if not RESULTS_PATH.exists():
        return {}

    try:
        with open(RESULTS_PATH, "r", encoding="utf-8") as file:
            saved = json.load(file)

        valid_ids = {case["id"] for case in test_cases}

        results_by_id = {}

        for result in saved.get("results", []):
            case_id = result.get("id")

            if case_id in valid_ids:
                results_by_id[case_id] = result

        return results_by_id

    except (json.JSONDecodeError, OSError, AttributeError) as error:
        print("Could not load previous results:", error)
        print("Starting with an empty evaluation history.")
        return {}


def get_status_code(error):
    for attribute in ("code", "status_code"):
        value = getattr(error, attribute, None)

        if value is not None:
            try:
                return int(value)
            except (TypeError, ValueError):
                pass

    return None


def is_daily_quota_error(error):
    error_text = str(error).lower()

    indicators = (
        "requests per day limit exceeded",
        "request per day limit exceeded",
        "generaterequestsperday",
        "perdayperproject",
    )

    return any(item in error_text for item in indicators)


def is_retryable_error(error):
    if is_daily_quota_error(error):
        return False

    status_code = get_status_code(error)
    error_text = str(error).lower()

    return (
        status_code in (429, 503)
        or "429" in error_text
        or "503" in error_text
        or "resource_exhausted" in error_text
        or "service_unavailable" in error_text
    )


def is_api_error(error):
    status_code = get_status_code(error)
    error_text = str(error).lower()
    error_module = type(error).__module__

    return (
        status_code is not None
        or error_module.startswith("google.genai")
        or "resource_exhausted" in error_text
        or "quota" in error_text
        or "rate limit" in error_text
    )


def generate_with_retry(generator, retrieval, rate_limiter):

    for attempt in range(1, MAX_ATTEMPTS + 1):

        rate_limiter.wait()
        rate_limiter.mark_request()

        try:
            return generator.generate(retrieval)

        except Exception as error:

            if is_daily_quota_error(error):
                raise

            if not is_retryable_error(error):
                raise

            if attempt == MAX_ATTEMPTS:
                raise

            status_code = get_status_code(error)
            error_text = str(error).lower()

            if (
                status_code == 429
                or "429" in error_text
                or "resource_exhausted" in error_text
            ):
                delay = RATE_LIMIT_RETRY_SECONDS
            else:
                delay = (
                    SERVICE_UNAVAILABLE_RETRY_SECONDS
                    * (2 ** (attempt - 1))
                )

            print(
                f"Temporary API error on attempt "
                f"{attempt}/{MAX_ATTEMPTS}: {error}"
            )
            print(f"Retrying in {delay} seconds...")
            time.sleep(delay)

    raise RuntimeError("Generation failed after all retry attempts.")


def order_results(test_cases, results_by_id):
    """Return saved results in the original test-case order."""

    return [
        results_by_id[case["id"]]
        for case in test_cases
        if case["id"] in results_by_id
    ]


def evaluate():

    test_cases = load_test_cases()

    results_by_id = load_existing_results(test_cases)

    completed_ids = {
        case_id
        for case_id, result in results_by_id.items()
        if result.get("actual_behavior") not in ERROR_STATUSES
    }

    pending_cases = [
        case for case in test_cases
        if case["id"] not in completed_ids
    ]

    print("\n" + "=" * 80)
    print("FORKE RAG GENERATION EVALUATION")
    print("=" * 80)

    print("Total test cases:", len(test_cases))
    print("Previously completed:", len(completed_ids))
    print("Cases to evaluate:", len(pending_cases))

    if not pending_cases:
        print("\nAll test cases are already completed.")
        print_final_summary(order_results(test_cases, results_by_id))
        return

    retriever = RetrievalService()
    generator = GenerationService()

    rate_limiter = RequestRateLimiter(
        REQUEST_INTERVAL_SECONDS
    )

    print("Request interval:", REQUEST_INTERVAL_SECONDS, "seconds")
    print("Maximum attempts per case:", MAX_ATTEMPTS)

    for case in pending_cases:

        case_id = case["id"]
        query = case["query"]
        expected = case["expected_behavior"]
        history = case.get("conversation_history", [])

        index = test_cases.index(case) + 1

        print("\n" + "-" * 80)
        print(f"Test {index}/{len(test_cases)}: {case_id}")
        print("Category:", case["category"])
        print("Question:", query)
        print("Expected behaviour:", expected)

        start_time = time.perf_counter()
        stage = "retrieval"
        retrieval = None

        try:
            retrieval = retriever.retrieve(
                query=query,
                conversation_history=history,
                top_k=5,
                candidate_k=20,
                use_query_expansion=True
            )

            stage = "generation"

            response = generate_with_retry(
                generator,
                retrieval,
                rate_limiter
            )

            latency_ms = round(
                (time.perf_counter() - start_time) * 1000,
                2
            )

            actual = response["status"]

            source_ids = {
                source["chunk_id"]
                for source in retrieval.get("sources", [])
            }

            citation_ids = response.get("citation_chunk_ids", [])

            if actual == "answer":
                citations_valid = (
                    bool(citation_ids)
                    and all(
                        citation_id in source_ids
                        for citation_id in citation_ids
                    )
                )
            else:
                citations_valid = None

            behaviour_passed = actual == expected

            result = {
                "id": case_id,
                "category": case["category"],
                "query": query,
                "expected_behavior": expected,
                "actual_behavior": actual,
                "behavior_passed": behaviour_passed,
                "contextualized_query": retrieval.get(
                    "contextualized_query", query
                ),
                "answer": response.get("answer", ""),
                "clarification_question": response.get(
                    "clarification_question", ""
                ),
                "citation_chunk_ids": citation_ids,
                "citations_valid": citations_valid,
                "retrieved_chunk_ids": list(source_ids),
                "latency_ms": latency_ms,
                "error_stage": None,
                "error": None
            }

            print("Actual behaviour:", actual)
            print(
                "Behaviour:",
                "PASS" if behaviour_passed else "FAIL"
            )
            print("Citation IDs:", citation_ids)

            if actual == "answer":
                print("Citations valid:", citations_valid)

            print("Latency:", latency_ms, "ms")

            if response.get("answer"):
                print("Answer:", response["answer"])

            if response.get("clarification_question"):
                print(
                    "Clarification:",
                    response["clarification_question"]
                )

        except Exception as error:

            latency_ms = round(
                (time.perf_counter() - start_time) * 1000,
                2
            )

            error_status = (
                "api_error"
                if is_api_error(error)
                else "evaluation_error"
            )

            source_ids = (
                [
                    source["chunk_id"]
                    for source in retrieval.get("sources", [])
                ]
                if retrieval else []
            )

            result = {
                "id": case_id,
                "category": case["category"],
                "query": query,
                "expected_behavior": expected,
                "actual_behavior": error_status,
                "behavior_passed": None,
                "contextualized_query": (
                    retrieval.get("contextualized_query", query)
                    if retrieval else None
                ),
                "answer": "",
                "clarification_question": "",
                "citation_chunk_ids": [],
                "citations_valid": None,
                "retrieved_chunk_ids": source_ids,
                "latency_ms": latency_ms,
                "error_stage": stage,
                "error": f"{type(error).__name__}: {error}"
            }

            print("Evaluation status:", error_status)
            print("Failed stage:", stage)
            print("ERROR:", result["error"])

        # Update by ID, never append duplicate test-case entries.
        results_by_id[case_id] = result

        current_results = order_results(test_cases, results_by_id)
        save_results(current_results)

        if (
            result["actual_behavior"] == "api_error"
            and is_daily_quota_error(
                Exception(result["error"])
            )
        ):
            print(
                "\nDaily API quota exhausted. "
                "Stopping the evaluation early."
            )
            break

    print_final_summary(
        order_results(test_cases, results_by_id)
    )


def save_results(results):

    completed_results = [
        result for result in results
        if result["actual_behavior"] not in ERROR_STATUSES
    ]

    passed = sum(
        result["behavior_passed"] is True
        for result in completed_results
    )

    failed = len(completed_results) - passed

    api_errors = sum(
        result["actual_behavior"] == "api_error"
        for result in results
    )

    evaluation_errors = sum(
        result["actual_behavior"] == "evaluation_error"
        for result in results
    )

    answer_results = [
        result for result in completed_results
        if result["actual_behavior"] == "answer"
    ]

    citation_valid_count = sum(
        result["citations_valid"] is True
        for result in answer_results
    )

    answer_count = len(answer_results)

    category_counts = Counter(
        result["category"] for result in results
    )

    category_results = {}

    for category in category_counts:

        category_cases = [
            result for result in results
            if result["category"] == category
        ]

        category_completed = [
            result for result in category_cases
            if result["actual_behavior"] not in ERROR_STATUSES
        ]

        category_passed = sum(
            result["behavior_passed"] is True
            for result in category_completed
        )

        category_results[category] = {
            "total": sum(
                case["category"] == category
                for case in load_test_cases()
            ),
            "completed": len(category_completed),
            "passed": category_passed,
            "failed": len(category_completed) - category_passed,
            "api_errors": sum(
                result["actual_behavior"] == "api_error"
                for result in category_cases
            ),
            "evaluation_errors": sum(
                result["actual_behavior"] == "evaluation_error"
                for result in category_cases
            ),
            "accuracy_percent": round(
                category_passed / len(category_completed) * 100,
                2
            ) if category_completed else None
        }

    successful_latencies = [
        result["latency_ms"]
        for result in completed_results
        if result.get("latency_ms") is not None
    ]

    average_latency = (
        round(
            sum(successful_latencies) / len(successful_latencies),
            2
        )
        if successful_latencies else None
    )

    total = len(load_test_cases())

    summary = {
        "total_cases": total,
        "evaluated_cases": len(results),
        "completed_cases": len(completed_results),
        "pending_cases": total - len(results),
        "passed": passed,
        "failed": failed,
        "api_errors": api_errors,
        "evaluation_errors": evaluation_errors,
        "behavior_accuracy_percent": round(
            passed / len(completed_results) * 100,
            2
        ) if completed_results else None,
        "answer_count": answer_count,
        "valid_citation_count": citation_valid_count,
        "citation_validity_percent": round(
            citation_valid_count / answer_count * 100,
            2
        ) if answer_count else None,
        "average_latency_ms": average_latency,
        "category_results": category_results
    }

    output = {
        "evaluation": "Forke RAG Generation Evaluation",
        "summary": summary,
        "results": results
    }

    with open(RESULTS_PATH, "w", encoding="utf-8") as file:
        json.dump(
            output,
            file,
            indent=4,
            ensure_ascii=False
        )


def print_final_summary(results):

    save_results(results)

    with open(RESULTS_PATH, "r", encoding="utf-8") as file:
        output = json.load(file)

    summary = output["summary"]

    print("\n" + "=" * 80)
    print("FINAL EVALUATION SUMMARY")
    print("=" * 80)

    print("Total test cases:", summary["total_cases"])
    print("Evaluated cases:", summary["evaluated_cases"])
    print("Completed cases:", summary["completed_cases"])
    print("Pending cases:", summary["pending_cases"])
    print("Passed:", summary["passed"])
    print("Behaviour mismatches:", summary["failed"])
    print("API errors:", summary["api_errors"])
    print("Evaluation errors:", summary["evaluation_errors"])

    accuracy = summary["behavior_accuracy_percent"]

    print(
        "Behaviour accuracy:",
        f"{accuracy}%"
        if accuracy is not None else "N/A"
    )

    print(
        "Valid citations:",
        f"{summary['valid_citation_count']}/"
        f"{summary['answer_count']}"
    )

    print(
        "Citation validity:",
        f"{summary['citation_validity_percent']}%"
        if summary["citation_validity_percent"] is not None
        else "N/A"
    )

    print(
        "Average latency:",
        f"{summary['average_latency_ms']} ms"
        if summary["average_latency_ms"] is not None
        else "N/A"
    )

    print("\nCategory-wise results:")

    for category, metrics in summary["category_results"].items():
        print(
            f"{category}: "
            f"{metrics['passed']}/{metrics['completed']} passed, "
            f"API errors: {metrics['api_errors']}, "
            f"evaluation errors: {metrics['evaluation_errors']}"
        )

    print("\nDetailed results saved to:")
    print(RESULTS_PATH)


if __name__ == "__main__":
    evaluate()

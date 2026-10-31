"""Measure how well the chunks can be found.

For each question we know which docs page should answer it. We search the chunks
with a simple keyword ranking (BM25, no API key needed) and check whether a chunk
of the right page is in the top 1, 3 and 5 results.

    python -m src.eval_retrieval                      # current settings
    python -m src.eval_retrieval --compare            # several --min-tokens settings
    python -m src.eval_retrieval --questions q.json   # add the team's real questions

q.json looks like: [{"q": "How do I claim a task?", "pages": ["claiming-a-task"]}]

The built-in questions were written by the pipeline author with the docs open, so
the numbers are a baseline, not a promise. Real user questions will score lower.
The final bot will also use embeddings, which this script does not measure.
"""
import argparse
import json
import math
import re
from collections import Counter

STOPWORDS = set(
    "a an and are as at be but by can do does for from how i if in into is it its me my of on or so "
    "that the their then there these they this to was what when where which who why will with you "
    "your we our us not no".split()
)

BUILT_IN = {
    "Direct (worded like the docs)": [
        ("How do I claim a task?", {"claiming-a-task"}),
        ("How long does the soft reservation last?", {"claiming-a-task"}),
        ("How do I get paid after my work is approved?", {"escrow-system", "account-settings"}),
        ("Where do I add my UPI ID?", {"account-settings"}),
        ("What is the FORKE_SUBMISSION.md file?", {"submitting-a-pr"}),
        ("Which branch should my pull request target?", {"branch-workflow"}),
        ("What does the AI review check?", {"review-pipeline"}),
        ("What is the verdict card?", {"verdict-card"}),
        ("How much commission does Forke charge?", {"for-founders", "escrow-system"}),
        ("How is XP calculated?", {"xp-system"}),
        ("How much XP do I get for a speed bonus?", {"xp-system"}),
        ("At what level do I get a public profile?", {"levels-and-unlocks", "profile"}),
        ("What is the trust score?", {"trust-score"}),
        ("What happens if I abandon a task after activating it?", {"claiming-a-task", "trust-score"}),
        ("What happens if my submission is rejected?", {"refunds-and-disputes", "review-pipeline"}),
        ("How do founders post a task?", {"for-founders"}),
        ("Which skill tracks are available?", {"skill-tracks"}),
        ("How do I connect my GitHub account?", {"github-connection", "for-developers"}),
        ("How do I contact support?", {"getting-support"}),
        ("Can I submit code written entirely by AI?", {"platform-policies"}),
    ],
    "Reworded (harder)": [
        ("Is my money safe before I start working?", {"escrow-system", "core-concepts"}),
        ("What if I am too slow and miss the deadline?", {"claiming-a-task", "trust-score"}),
        ("Can I push my code straight to the main repo?", {"branch-workflow", "github-connection"}),
        ("Why was my PR rejected automatically?", {"review-pipeline", "branch-workflow", "refunds-and-disputes"}),
        ("How do I level up faster?", {"xp-system", "levels-and-unlocks"}),
        ("Do I need to pay anything to join as a developer?", {"for-developers", "escrow-system"}),
        ("When does the clock start ticking on my task?", {"claiming-a-task"}),
        ("Who decides if my work is good enough?", {"verdict-card", "review-pipeline", "welcome"}),
    ],
    "Informal (typos, chatty)": [
        ("hw do i get my money out", {"account-settings", "escrow-system", "for-developers"}),
        ("can i start without github", {"github-connection", "for-developers"}),
        ("whats the minimum level for next.js tasks", {"skill-tracks", "browsing-the-feed"}),
        ("i claimed a task and forgot about it, what now", {"claiming-a-task", "trust-score"}),
        ("do you take a cut of my earnings", {"for-founders", "escrow-system"}),
        ("how much xp for level 10", {"xp-system", "levels-and-unlocks"}),
        ("my build failed do i still get paid", {"review-pipeline", "refunds-and-disputes", "escrow-system"}),
        ("what happens to my branch after the task is done", {"branch-workflow"}),
        ("is it ok to use chatgpt to write my code", {"platform-policies"}),
        ("how big are the tasks and how long do they take", {"core-concepts", "browsing-the-feed"}),
        ("can founders pick a developer themselves", {"for-founders"}),
        ("how do i show my work to recruiters", {"profile"}),
    ],
}


def stem(word):
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 5 and word.endswith("ing"):
        return word[:-3]
    if len(word) > 4 and word.endswith("ed"):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def tokenize(text):
    return [stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOPWORDS]


class Bm25:
    def __init__(self, dataset, k1=1.5, b=0.75):
        self.dataset, self.k1, self.b = dataset, k1, b
        self.docs = [tokenize(item["embedding_text"]) for item in dataset]
        self.tf = [Counter(d) for d in self.docs]
        self.avg_len = sum(len(d) for d in self.docs) / max(len(self.docs), 1)
        df = Counter(t for d in self.docs for t in set(d))
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def search(self, question, k=5):
        query = tokenize(question)
        scored = []
        for i, tf in enumerate(self.tf):
            length = len(self.docs[i]) or 1
            score = 0.0
            for term in query:
                if term in tf:
                    f = tf[term]
                    score += self.idf[term] * f * (self.k1 + 1) / (
                        f + self.k1 * (1 - self.b + self.b * length / self.avg_len))
            if score > 0:
                scored.append((score, i))
        scored.sort(key=lambda pair: -pair[0])
        return [self.dataset[i] for _, i in scored[:k]]


def evaluate(dataset, questions):
    """questions = [(text, {page ids})]. Returns hit counts for the top 1, 3 and 5."""
    index = Bm25(dataset)
    hits = {1: 0, 3: 0, 5: 0}
    missed = []
    for text, pages in questions:
        results = index.search(text, 5)
        rank = next((i for i, item in enumerate(results, 1) if item["doc_id"] in pages), None)
        for k in hits:
            if rank is not None and rank <= k:
                hits[k] += 1
        if rank is None or rank > 1:
            missed.append((text, rank, [item["chunk_id"] for item in results[:3]]))
    return {"total": len(questions), "hits": hits, "missed": missed}


def load_questions(path):
    with open(path, encoding="utf-8") as file:
        data = json.load(file)
    if not isinstance(data, list):
        raise ValueError("the questions file must be a list")
    questions = []
    for number, item in enumerate(data, 1):
        if not isinstance(item, dict) or not isinstance(item.get("q"), str) or not item["q"].strip():
            raise ValueError(f"question {number}: needs a text in 'q'")
        pages = item.get("pages")
        if not isinstance(pages, list) or not pages or not all(isinstance(p, str) for p in pages):
            raise ValueError(f"question {number}: 'pages' must be a list of page ids")
        questions.append((item["q"].strip(), set(pages)))
    return questions


def question_sets(extra=None):
    sets = dict(BUILT_IN)
    if extra:
        sets["Team questions (from file)"] = extra
    return sets


def _row(label, result):
    n, h = result["total"], result["hits"]
    return f"  {label:<34} top1 {h[1]:>2}/{n:<3} top3 {h[3]:>2}/{n:<3} top5 {h[5]:>2}/{n:<3}"


def report(dataset, sets, show_misses=True):
    tokens = [item["token_count"] for item in dataset]
    print(f"{len(dataset)} chunks, tokens per chunk min {min(tokens)} / avg {sum(tokens) // len(tokens)} / max {max(tokens)}")
    total = {1: 0, 3: 0, 5: 0}
    count = 0
    for name, questions in sets.items():
        result = evaluate(dataset, questions)
        print(_row(name, result))
        for k in total:
            total[k] += result["hits"][k]
        count += result["total"]
        if show_misses:
            for text, rank, top in result["missed"]:
                print(f"      not first: {text!r} (found at rank {rank}; top: {', '.join(top)})")
    print(_row("ALL", {"total": count, "hits": total}))
    return {"total": count, "hits": total}


def main(argv=None):
    from src.dataset_exporter import build_dataset
    from src.document_loader import load_documents

    parser = argparse.ArgumentParser(description="Check how well the chunks can be found")
    parser.add_argument("--questions", help="JSON file with the team's own questions")
    parser.add_argument("--compare", action="store_true", help="try several --min-tokens settings")
    parser.add_argument("--min-tokens", type=int, default=40)
    args = parser.parse_args(argv)

    extra = load_questions(args.questions) if args.questions else None
    sets = question_sets(extra)
    documents = load_documents()

    settings = (40, 150, 300) if args.compare else (args.min_tokens,)
    for min_tokens in settings:
        print(f"\n=== min_tokens = {min_tokens} ===")
        report(build_dataset(documents, min_tokens=min_tokens), sets, show_misses=not args.compare)
    print("\nKeyword search only. Questions written by the pipeline author; add real ones with --questions.")


if __name__ == "__main__":
    main()

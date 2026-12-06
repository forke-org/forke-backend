# Forke docs search with Amazon Bedrock

The Go backend runs the documentation search and refreshes the index from
`https://www.forke.space/helper-rag.txt` on startup and hourly afterward. It
combines lexical search and Titan embeddings, then uses Converse to answer with
links to the sources. Failed refreshes keep the previous index and retry after
five minutes. A separate cron or Python service is unnecessary.

## AWS account and permissions

Use a dedicated AWS workload identity and the Go SDK's default credential
chain. Keep credentials out of Git and the marketing environment. For local
development, an AWS CLI SSO profile works with `AWS_PROFILE`. On the Oracle
host, configure a credential source for the backend service user, preferably
temporary credentials through a managed provider such as IAM Roles Anywhere.

The default models are Titan Text Embeddings V2 and Nova Lite in US East
(N. Virginia). Grant the backend identity this policy for the default setup:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": "bedrock:InvokeModel",
      "Resource": [
        "arn:aws:bedrock:us-east-1::foundation-model/amazon.titan-embed-text-v2:0",
        "arn:aws:bedrock:us-east-1::foundation-model/amazon.nova-lite-v1:0"
      ]
    }
  ]
}
```

If you choose Mumbai, configure `DOCS_SEARCH_AWS_REGION=ap-south-1` and
`DOCS_SEARCH_CHAT_MODEL=apac.amazon.nova-lite-v1:0`. Scope the permissions to
Titan in Mumbai and the selected Nova inference profile and its destination
model ARNs. Check your account's regional policy before enabling cross-region
inference.

- [Titan model and regions](https://docs.aws.amazon.com/bedrock/latest/userguide/knowledge-base-supported.html)
- [Nova Lite region and profile support](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-nova-lite.html)
- [Bedrock inference permissions](https://docs.aws.amazon.com/bedrock/latest/userguide/inference.html)
- [IAM Roles Anywhere](https://docs.aws.amazon.com/rolesanywhere/latest/userguide/introduction.html)

## Enable and verify

1. Create a persistent directory writable by the Go backend service user. Set
   `DOCS_SEARCH_INDEX` to a file inside it. The default is
   `/var/lib/forke-backend/docs-search/index.json`.
2. Set `DOCS_SEARCH_ENABLED=true` and a dedicated random
   `DOCS_SEARCH_TOKEN` of at least 32 characters in the backend server environment.
   Set the same token in the marketing server environment.
3. Restart the backend and wait for the first index build. The search route
   returns `503` while it warms. Requests use a global rate and concurrency
   limit to constrain model usage.
4. From the host, verify `POST /api/v1/docs/search` with a bearer token and
   `{"query":"How do I install the Forke Mail CLI?"}`. Check that the answer
   cites the published CLI guide. Also test a question the docs cannot answer.
5. Restart the marketing app after setting the shared server-only token.
   The button checks backend index readiness and uses the same-origin proxy at
   `/api/docs/search`. Set `DOCS_SEARCH_BACKEND_URL` if the backend is not at
   `http://127.0.0.1:8080`. Existing local docs search stays available.

To disable the feature, remove the marketing build flag and set
`DOCS_SEARCH_ENABLED=false` on the Go backend.

For model failover, set `DOCS_SEARCH_CHAT_MODELS` to a space-separated list of model IDs permitted by the AWS identity. The first available model answers.

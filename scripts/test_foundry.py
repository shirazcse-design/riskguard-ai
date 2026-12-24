import os
import time
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

endpoint = os.environ["AZURE_OPENAI_ENDPOINT"].rstrip("/")

if not endpoint.endswith("/openai/v1"):
    endpoint += "/openai/v1"

client = OpenAI(
    api_key=os.environ["AZURE_OPENAI_API_KEY"],
    base_url=endpoint + "/",
    timeout=60.0,
    max_retries=0
)

models = [
    os.environ["AZURE_OPENAI_SMALL_MODEL"],
    os.environ["AZURE_OPENAI_LARGE_MODEL"]
]

for model in models:
    start = time.perf_counter()

    response = client.responses.create(
        model=model,
        input="Respond with exactly: RiskGuard AI ready.",
        max_output_tokens=512
    )

    elapsed = time.perf_counter() - start

    print(f"\nModel: {model}")
    print(f"Response: {response.output_text}")
    print(f"Latency: {elapsed:.2f} seconds")

    assert response.output_text.strip() == "RiskGuard AI ready."
    print("Status: PASS")

embedding_model = os.environ["AZURE_OPENAI_EMBEDDING_MODEL"]

start = time.perf_counter()

response = client.embeddings.create(
    model=embedding_model,
    input="Enterprise risk assessment and mitigation."
)

elapsed = time.perf_counter() - start
dimensions = len(response.data[0].embedding)

print(f"\nEmbedding model: {embedding_model}")
print(f"Dimensions: {dimensions}")
print(f"Latency: {elapsed:.2f} seconds")

assert dimensions == 1536
print("Status: PASS")

print("\nAll Foundry connectivity tests passed!")

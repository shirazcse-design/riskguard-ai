from dotenv import load_dotenv
from langfuse import get_client

load_dotenv()

langfuse = get_client()

if not langfuse.auth_check():
    raise RuntimeError("Langfuse authentication failed.")

print("Langfuse authentication successful!")

with langfuse.start_as_current_observation(
    name="riskguard-connectivity-test",
    as_type="span"
) as span:
    span.update(
        input={"test": "RiskGuard AI connectivity"},
        output={"status": "success"},
        metadata={"environment": "development"}
    )

langfuse.flush()

print("Test trace submitted!")

"""Application code under check: claim a tool call's dispatch in Redis, then enqueue its job.

It knows nothing of tla-py; the models bind redis and outbox to stand-ins, as a test would.
"""

from redis.asyncio import Redis

DISPATCH_TTL_SECONDS = 600


class Outbox:
    """Where jobs go; production writes them to Postgres."""

    async def enqueue(self, job: str) -> None:
        raise NotImplementedError


redis = Redis.from_url("redis://localhost:6379")  # production; models bind a stand-in
outbox = Outbox()


def dispatch_key(conversation_id: str, tool_call_id: str) -> str:
    return f"dispatch:{conversation_id}:{tool_call_id}"


async def dispatch(conversation_id: str, tool_call_id: str) -> bool:
    """Claim, then enqueue; a failure after the claim leaves it held until its TTL runs out."""
    key = dispatch_key(conversation_id, tool_call_id)
    if not await redis.set(key, "1", nx=True, ex=DISPATCH_TTL_SECONDS):
        return False
    await outbox.enqueue(tool_call_id)
    return True


async def dispatch_releasing(conversation_id: str, tool_call_id: str) -> bool:
    """Claim, then enqueue, and give the claim back when either step fails."""
    key = dispatch_key(conversation_id, tool_call_id)
    try:
        if not await redis.set(key, "1", nx=True, ex=DISPATCH_TTL_SECONDS):
            return False
        await outbox.enqueue(tool_call_id)
    except Exception:
        await redis.delete(key)
        raise
    return True

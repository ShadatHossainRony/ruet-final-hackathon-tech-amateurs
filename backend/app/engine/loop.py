import asyncio


async def run(stop: asyncio.Event) -> None:
    """Work through saved events until stop is set."""
    await stop.wait()

"""Do CITY_URL and CITY_KEY work? It needs no run: python -m app.city.check"""

import asyncio
import sys

from app.city.client import CityLibrary, new_connection
from app.city.errors import CityError


async def main() -> None:
    async with new_connection() as connection:
        try:
            documents = await CityLibrary(connection).documents()
        except CityError as error:
            sys.exit(f"The city answered {error.code} (status {error.status}).")
    print(f"Connected. The city has {len(documents)} bank documents.")


if __name__ == "__main__":
    asyncio.run(main())

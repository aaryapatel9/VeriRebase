import secrets
from pathlib import Path

with Path(".env").open("x") as f:
    for name in ("POSTGRES_PASSWORD", "LOCAL_KEY"):
        print(name + "=" + secrets.token_hex(32), file=f)
print("Created .env for local use.")

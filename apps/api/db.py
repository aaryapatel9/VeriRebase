import argparse
import hashlib
import os
import secrets
from uuid import uuid4

from dotenv import load_dotenv
from sqlalchemy import Engine, create_engine, select

from migrations.schema_001 import keys, projects

load_dotenv()
engine = create_engine(
    os.getenv("DATABASE_URL", "sqlite:///local.db"), pool_pre_ping=True
)
broker = os.getenv("REDIS_URL")


def uid():
    return str(uuid4())


def digest(value: str):
    return hashlib.sha256(value.encode()).hexdigest()


def issue_key(db: Engine, slug: str, scopes="read write", token=None):
    token = token or "vr_" + secrets.token_urlsafe(32)
    if len(token) < 32:
        raise ValueError("Use a random token of at least 32 characters")
    with db.begin() as conn:
        project = conn.scalar(select(projects.c.id).where(projects.c.slug == slug))
        if not project:
            project = uid()
            conn.execute(projects.insert().values(id=project, slug=slug, name=slug))
        existing = conn.execute(
            select(keys).where(keys.c.secret_hash == digest(token))
        ).first()
        if existing:
            if (
                existing.project_id != project
                or existing.scopes != scopes
                or existing.revoked_at
            ):
                raise ValueError("Key unavailable")
        else:
            conn.execute(
                keys.insert().values(
                    id=uid(),
                    project_id=project,
                    prefix=token[:9],
                    secret_hash=digest(token),
                    scopes=scopes,
                )
            )
    return token


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("slug")
    parser.add_argument("--read-only", action="store_true")
    parser.add_argument("--bootstrap", action="store_true")
    args = parser.parse_args()
    if args.bootstrap:
        issue_key(engine, args.slug, token=os.environ["LOCAL_KEY"])
    else:
        print(issue_key(engine, args.slug, "read" if args.read_only else "read write"))

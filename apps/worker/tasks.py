from celery import Celery

from apps.api.db import broker, engine
from apps.worker.answers import process_answer
from apps.worker.changes import process as process

app = Celery("verirebase", broker=broker)
app.conf.beat_schedule = {
    "check-queue": {"task": "drain", "schedule": 3.0, "options": {"expires": 5}}
}


@app.task(name="drain")
def drain():
    for _ in range(20):
        compared = process(engine)
        if not process_answer(engine) and not compared:
            break

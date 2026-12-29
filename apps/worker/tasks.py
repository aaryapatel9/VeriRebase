from celery import Celery

from apps.api.db import broker, engine
from apps.worker.answers import process_answer
from apps.worker.changes import process as process
from apps.worker.impacts import process_impact
from apps.worker.outbox import dispatch

app = Celery("verirebase", broker=broker)
app.conf.beat_schedule = {
    "publish": {"task": "publish_pending", "schedule": 2.0, "options": {"expires": 5}},
    "recover": {"task": "drain", "schedule": 12.0, "options": {"expires": 10}},
}


@app.task(name="work", acks_late=True)
def work(kind, job_id):
    handler = {"impact": process_impact, "change": process, "answer": process_answer}[
        kind
    ]
    handler(engine, job_id=job_id)


@app.task(name="publish_pending")
def publish_pending():
    dispatch(engine, lambda kind, job: work.apply_async(args=(kind, job), retry=False))


@app.task(name="drain")
def drain():
    for _ in range(20):
        compared = process(engine)
        answered = process_answer(engine)
        if not process_impact(engine) and not answered and not compared:
            break

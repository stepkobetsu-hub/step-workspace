from render import Retry, TaskContext, Workflows
from probe import preflight, run_probe
from focused import run as run_focused
from reporting_schedule import reporting_schedule
from integration import registration_snapshot as snapshot, collect_reconciliation as reconcile

# Do not retry failed logins: avoid account lockouts and uncertain repeated submissions.
app = Workflows(default_retry=Retry(max_retries=0, wait_duration_ms=1000), default_timeout=180)

@app.task(name='browser_preflight', timeout_seconds=60)
async def browser_preflight(_ctx: TaskContext):
    return await preflight()

@app.task(name='login_lookup_probe', timeout_seconds=180)
async def login_lookup_probe(_ctx: TaskContext, target: str = 'all'):
    return await run_probe(target)

@app.task(name='focused_status_and_form_check', timeout_seconds=180)
async def focused_status_and_form_check(_ctx: TaskContext, student_code: str):
    return await run_focused(student_code)

@app.task(name='registration_snapshot', timeout_seconds=300)
async def registration_snapshot(_ctx: TaskContext):
    return await snapshot()

@app.task(name='collect_reconciliation', timeout_seconds=1200)
async def collect_reconciliation(_ctx: TaskContext, run_id: str, students: list):
    return await reconcile(run_id, students)

@app.task(name='collect_reporting_schedule', timeout_seconds=90)
async def collect_reporting_schedule(_ctx: TaskContext):
    return await reporting_schedule()

if __name__ == '__main__':
    app.start()

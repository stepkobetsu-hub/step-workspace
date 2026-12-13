from render import Retry, TaskContext, Workflows
from probe import preflight, run_probe
from focused import run as run_focused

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

if __name__ == '__main__':
    app.start()

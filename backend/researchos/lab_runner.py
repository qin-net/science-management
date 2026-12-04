"""The explicit execution seam for compiled experiment-flow jobs.

No experiment execution service is deployed in this repository. This adapter never runs a
command and never reports a job as successful: it answers ``unavailable`` so callers can show
that the job was compiled but not submitted. The job description follows the runner contract
``researchos.runner.job.v1`` and contains no shell command or arbitrary executable path.
"""

RUNNER_CONTRACT = "researchos.runner.job.v1"
RUNNER_UNAVAILABLE = "runner_unavailable"


class UnavailableRunner:
    """A Runner that is not configured. ``submit`` returns a non-success state."""

    status = "unavailable"
    code = RUNNER_UNAVAILABLE

    def submit(self, job: dict) -> dict:
        if job.get("contract") != RUNNER_CONTRACT:
            raise ValueError("unknown runner contract")
        return {
            "status": "unavailable",
            "code": self.code,
            "message": "no experiment runner is configured for this deployment",
            "job_contract": RUNNER_CONTRACT,
        }


def get_runner() -> UnavailableRunner:
    return UnavailableRunner()

"""Minimal JupyterHub configuration for the optional docker-compose.jupyterhub.yml stack.

Only the single dedicated runner user is allowed. The ResearchOS API token is registered as
an admin service so it can read the user model and spawn/stop that user's server. All
credentials arrive from the environment; nothing is committed.
"""

import os

c = get_config()  # noqa: F821 - provided by JupyterHub at runtime

username = os.environ.get("JUPYTERHUB_USERNAME", "researchos-runner")
token = os.environ["JUPYTERHUB_API_TOKEN"]

c.JupyterHub.bind_url = "http://:8000"
c.JupyterHub.db_url = "sqlite:////srv/jupyterhub/data/jupyterhub.sqlite"
c.JupyterHub.cookie_secret_file = "/srv/jupyterhub/data/jupyterhub_cookie_secret"
c.JupyterHub.network_name = "jupyterhub-network"
c.JupyterHub.admin_users = {username}

c.JupyterHub.services = [
    {"name": "researchos", "api_token": token, "admin": True},
]

# The DummyAuthenticator is only for a single dedicated service user behind a private
# network. Do not expose this stack to end users; replace it with OIDC/LDAP for humans.
c.JupyterHub.authenticator_class = "jupyterhub.auth.DummyAuthenticator"
c.DummyAuthenticator.password = os.environ.get("JUPYTERHUB_RUNNER_PASSWORD", "change-me")
c.Authenticator.allowed_users = {username}

c.JupyterHub.spawner_class = "dockerspawner.DockerSpawner"
c.DockerSpawner.image = os.environ.get(
    "JUPYTER_SINGLEUSER_IMAGE", "quay.io/jupyter/scipy-notebook:2025-01-01"
)
c.DockerSpawner.network_name = "jupyterhub-network"
c.DockerSpawner.remove = True
c.DockerSpawner.mem_limit = "768M"
c.DockerSpawner.cpu_limit = 1.0
c.Spawner.default_url = "/lab"
c.Spawner.start_timeout = 180
c.Spawner.http_timeout = 60

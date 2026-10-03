# Pod provisioning

Reusable RunPod provisioning workflow for projects that need a GPU backend.

Entry point: [ensure a pod](docs/ensure-pod.md). This is currently an operator/agent workflow, not an executable provisioning tool.

A calling project supplies its pod ID (if known), resource requirements, and required connection details. Check the provider first: reuse a suitable running pod, start a suitable stopped pod, or provision a replacement only when absence is confirmed. Return the pod ID, SSH connection, exposed ports, and readiness result to the calling project. That project then deploys its own application.

No Python dependencies or local service are required for this documentation project. Verification consists of checking the provider state and connectivity during an authorized provisioning run. Shutdown and deletion are separate lifecycle actions, not part of ensuring a pod.

Do not create paid resources solely because an application health check or SSH connection fails. See the workflow for handling unknown state and incompatible resources.

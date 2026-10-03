# Ensure a RunPod pod exists and is ready

## Inputs from the calling project

- Existing pod ID, if known, and which projects share it.
- Required GPU/VRAM, CUDA/container requirements, disk sizes and persistence requirements.
- Required exposed ports, SSH access requirements, and preferred region.
- Approved resource configuration and spending limit for creation or starting billable compute.
- Provider credentials through the execution environment; do not put secrets in project files.

Do not copy one application's port, token, model, or Python environment into this shared workflow.

## Check first

1. Query the authenticated RunPod account for the supplied pod ID. If no ID is supplied, inspect the account for a suitable pod identified by the caller's ownership/name conventions before creating one.
2. If a suitable pod is running, reuse it and check readiness.
3. If a suitable pod is stopped, start that pod within the authorized resource and spending scope, then check readiness.
4. If the provider confirms the pod no longer exists and there is no suitable reusable pod, provision one using the caller's approved configuration.
5. Authentication failures, provider outages, timeouts, and inaccessible SSH or application endpoints mean state is unknown. Resolve the lookup failure; do not treat it as proof that a pod is missing.
6. If an existing pod is incompatible, report the mismatch and plan a separate suitable pod. Do not terminate, replace, or reconfigure resources used by other projects without authorization.

Before creation, repeat the lookup to reduce duplicate creation when multiple agents or projects are working concurrently. Give one agent ownership of the provisioning operation. If a create request times out, inspect account state before retrying.

## Provision when absent

1. Select a CUDA-capable container/template and GPU satisfying the caller's requirements.
2. Configure disk storage and required public ports, including the proxy port if the application uses one.
3. Configure authorized SSH access and create the pod in the authenticated account.
4. Record the returned pod ID immediately in the calling project's deployment documentation. Record the selected resources and storage lifetime; do not assume container-local paths survive pod replacement.
5. Wait for provider status to indicate running, then verify SSH access and GPU visibility with `nvidia-smi`.
6. Verify the requested ports are configured. Application endpoints can be verified only after the calling project deploys its service.

Use the provider's current supported interface during an actual run. This document defines the decision workflow; automated provider lookup/start/create commands are not implemented yet.

## Return to the caller

Return pod ID, provider status, GPU/VRAM, SSH connection details, exposed ports and public proxy bases, storage persistence details, and readiness findings. Report any incomplete checks explicitly.

The calling project owns application installation, Python packages, model caches, credentials, nginx routes, service startup/shutdown, and application health checks. For sub2, continue with [its deployment guide](../../sub2/docs/provisioning.md).

## Stop or delete

Stopping compute and deleting resources are separate explicit operations. Check all consuming projects first, preserve required data, and document the storage/billing consequences before executing them.

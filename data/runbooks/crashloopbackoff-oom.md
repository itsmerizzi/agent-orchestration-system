# CrashLoopBackOff and out of memory kills

Symptoms: container restarted many times, CrashLoopBackOff, "out of memory, process killed by the kernel", queue depth growing because no consumer is alive.

Steps:
1. Read the last container logs and the termination reason; OOMKilled means the memory limit is too low or there is a leak.
2. Compare memory usage with the limit over the last day.
3. Raise the memory limit by 50% as a first mitigation and restart the workload.
4. If memory grows without bound after the restart, roll back the last deploy and open a ticket for the owning team.

A restart of a standard tier service does not need approval.

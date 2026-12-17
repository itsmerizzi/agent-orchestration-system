# Disk usage above 85%

Symptoms: disk usage alert on a node or volume, write errors, "no space left on device".

Steps:
1. Find the largest directories with du; logs and temporary files are the usual cause.
2. Rotate and compress old logs, delete temporary files older than 7 days.
3. If data growth is real, expand the volume and open a capacity ticket.

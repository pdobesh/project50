"""pytest -p evals.offline_pytest: the whole test run has no network (evals/offline.py).

The evals job installs boto3 for Strands, so its tests run like its replay: nothing can reach AWS."""

from evals import offline

offline.forbid_network()

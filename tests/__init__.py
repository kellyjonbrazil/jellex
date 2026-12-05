import faulthandler
import sys

# The tests take about a minute. If they run for much longer, something
# hangs (e.g. on a CI runner): print where every thread is, and exit
# instead of waiting until the CI job is cancelled.
SUITE_TIMEOUT_SECONDS = 300

faulthandler.dump_traceback_later(SUITE_TIMEOUT_SECONDS, exit=True, file=sys.__stderr__)

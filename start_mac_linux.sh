#!/bin/sh
# Starts OpenBioRecorder. The first start prepares everything it needs in the folder .venv.
#   ./start_mac_linux.sh          open the app
#   ./start_mac_linux.sh demo     try it with simulated sensors
cd "$(dirname "$0")" || exit 1

if [ ! -f .venv/ready.txt ]; then
    echo "Preparing OpenBioRecorder. This is done once and takes a few minutes."
    if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
        echo "Please install Python 3.10 or newer from https://www.python.org/downloads/ and start again."
        exit 1
    fi
    if ! { [ -x .venv/bin/python ] || python3 -m venv .venv; } ||
       ! .venv/bin/python -m pip install --disable-pip-version-check -e ".[neon,matlab]"; then
        echo "The preparation stopped. docs/troubleshooting.md explains what to do."
        exit 1
    fi
    echo "ready" > .venv/ready.txt
fi

exec .venv/bin/python -m openbiorecorder "$@"

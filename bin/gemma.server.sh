#!/bin/bash

set -e

source /etc/profile.d/ajmobile_env.sh
source /python/.venv/bin/activate
/python/bin/gemma-4-server-final "${@}"

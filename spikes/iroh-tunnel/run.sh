#!/bin/bash
cd "$(dirname "$0")/../.." && exec uv run -q --project python --extra engine --extra dev --with iroh==2.0.0 python "$@"

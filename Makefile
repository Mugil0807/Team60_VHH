# Person 3 targets. Person 1 adds up / migrate / seed; Person 3 adds serve / setup with the API.
PY ?= python

.PHONY: test validate eval eval-sealed

test:
	$(PY) -m pytest -q

validate:
	$(PY) -m eval.scenarios scenarios/dev/dev_v1.jsonl --set dev
	$(PY) -m eval.scenarios scenarios/sealed/sealed_v1.jsonl --set sealed
	$(PY) -m eval.sealed_guard verify scenarios/sealed/sealed_v1.jsonl

eval:
	$(PY) -m eval.run_eval --set dev --mode hybrid
	$(PY) -m eval.run_eval --set dev --mode baseline
	$(PY) -m eval.compare_modes --set dev

# Run ONCE after the 17:00 code freeze. A second run per mode is refused unless --rerun-reason is given.
eval-sealed:
	$(PY) -m eval.sealed_guard verify scenarios/sealed/sealed_v1.jsonl
	$(PY) -m eval.run_eval --set sealed --mode hybrid
	$(PY) -m eval.run_eval --set sealed --mode baseline
	$(PY) -m eval.compare_modes --set sealed

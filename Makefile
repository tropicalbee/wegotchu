.PHONY: setup test lint smoke

setup test lint smoke:
	python tasks.py $@

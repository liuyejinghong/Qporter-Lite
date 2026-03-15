.PHONY: install doctor status

install:
	pip install -e .

doctor:
	qporter doctor

status:
	qporter status

FROM python:3.12-slim
COPY worker.py /worker.py
WORKDIR /work
ENTRYPOINT ["/usr/local/bin/python3","-ISB","/worker.py"]

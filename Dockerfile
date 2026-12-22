FROM python:3.12-slim
WORKDIR /app
COPY variant ./variant
COPY demo.py ./
COPY tests ./tests
RUN python3 -m unittest discover -s tests
CMD ["python3", "demo.py"]

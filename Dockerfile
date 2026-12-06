FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
COPY evals ./evals
RUN pip install --no-cache-dir -e . && useradd -m app && chown -R app /app
USER app
# Mock mode by default. To use Ollama on the host:
#   docker run --rm -e OLLAMA_HOST=http://host.docker.internal:11434 fieldbrief demo --provider ollama
ENTRYPOINT ["python", "-m", "fieldbrief", "--root", "/app"]
CMD ["demo"]

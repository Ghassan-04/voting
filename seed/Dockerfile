FROM python:3.12.16-slim
WORKDIR /seed
RUN addgroup --system seed && adduser --system --ingroup seed seed
COPY --chown=seed:seed . .
USER seed
CMD ["python", "seed.py"]
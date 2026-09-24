FROM python:3.11-slim

WORKDIR /app

# Install dependencies first for better layer caching
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
# НЕ копируем .env в образ: секреты передаются только через переменные окружения
# (docker-compose environment / секрет-менеджер), чтобы не утекали в слои Docker-образа.
COPY main.py bot.py database.py game_logic.py config_reader.py security.py broadcast_engine.py admin_router.py ./

# Expose the FastAPI port
EXPOSE 8000

# Run uvicorn with the FastAPI app
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
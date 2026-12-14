# RouteAPI – AI Gateway

An AI-powered, multi-provider API gateway designed to provide unified access to multiple AI model providers, with secure API key management, request routing, and wallet-based billing.

## Current Features

- FastAPI backend with OpenAPI documentation
- Async SQLAlchemy 2 database engine
- Redis connection
- Liveness and readiness health endpoints
- PostgreSQL database integration
- Docker Compose configuration
- Database migrations using Alembic
- API key authentication and security foundations
- Multi-provider gateway architecture
- Wallet-based billing foundations

## Prerequisites

- Python 3.11+
- Docker Desktop
- Git

## Quick Start

### 1. Clone the repository

```bash
git clone https://github.com/vigneshbala-r/RouteAPI.git
cd RouteAPI
```

### 2. Configure environment variables

Copy the environment template.

Windows PowerShell:

```powershell
Copy-Item .env.example .env
```

Linux/macOS:

```bash
cp .env.example .env
```

Update `.env` with your local configuration and credentials.

### 3. Start the services

```bash
docker compose up --build
```

### 4. Access the API

- API: http://localhost:8000
- Swagger UI: http://localhost:8000/docs
- Liveness: http://localhost:8000/health/live
- Readiness: http://localhost:8000/health/ready

The readiness endpoint checks PostgreSQL and Redis availability.

## Run Backend Without Docker

Navigate to the backend directory:

```bash
cd backend
```

Create a virtual environment:

```bash
python -m venv .venv
```

Activate it on Windows:

```powershell
.venv\Scripts\Activate.ps1
```

Install dependencies:

```bash
pip install -r requirements.txt
```

Start the application:

```bash
uvicorn app.main:app --reload
```

## Stop Services

```bash
docker compose down
```

To remove database and cache volumes as well:

```bash
docker compose down -v
```

Warning: Removing volumes deletes the persisted local database and cache data.

## Project Structure

```text
RouteAPI/
├── backend/
│   ├── app/
│   │   ├── api/
│   │   ├── auth/
│   │   ├── billing/
│   │   ├── core/
│   │   ├── models/
│   │   ├── providers/
│   │   ├── routing/
│   │   ├── schemas/
│   │   ├── services/
│   │   └── workers/
│   ├── migrations/
│   ├── tests/
│   ├── Dockerfile
│   ├── alembic.ini
│   └── requirements.txt
├── frontend/
├── .env.example
├── .gitignore
├── docker-compose.yml
└── README.md
```

## Project Status

RouteAPI is under active development. Features and architecture will evolve as development progresses.

## Repository

https://github.com/vigneshbala-r/RouteAPI

import os
from dotenv import load_dotenv

load_dotenv()


class Settings:
    APP_NAME: str = os.getenv("APP_NAME", "RouteAPI")
    APP_ENV: str = os.getenv("APP_ENV", "development")
    DEBUG: bool = os.getenv("DEBUG", "False").lower() == "true"

    DATABASE_URL: str = os.getenv("DATABASE_URL", "postgresql+psycopg://postgres:vignesh@localhost:5432/routeapi")
    REDIS_URL: str = os.getenv("REDIS_URL", "redis://localhost:6379/0")

    JWT_SECRET: str = os.getenv("JWT_SECRET", "")
    API_KEY_SECRET: str = os.getenv("API_KEY_SECRET", "")
    
    TOPBILLING_API_KEY: str = os.getenv("TOPBILLING_API_KEY", "")
    TOPBILLING_BASE_URL: str = os.getenv(
    "TOPBILLING_BASE_URL",
    "https://api.topbilling.in/v1"
)


settings = Settings()

"""Point d’entrée des services Windows (NSSM) : python -m uvicorn main:app --host 127.0.0.1 --port 8001

La configuration de la société est lue dans le fichier désigné par API_CONFIG_FILE
(ex. C:\\API_Akuiteo_SMI\\config\\fondasol.env), fourni par NSSM (AppEnvironmentExtra).
"""
from app.main import get_app

app = get_app()

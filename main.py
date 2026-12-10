import os
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from auth_utils import hasher_mot_de_passe
from database import Base, SessionLocal, engine
from models import Utilisateur
from routers import (
    auth,
    caisse,
    cotisations,
    dashboard,
    evenements,
    membres,
    paiement_ligne,
    parametres,
    prestations,
)

BASE_DIR = Path(__file__).resolve().parent

Base.metadata.create_all(bind=engine)


def initialiser_admin_par_defaut() -> None:
    db = SessionLocal()
    try:
        if db.query(Utilisateur).count() == 0:
            mot_de_passe_initial = os.getenv("ADMIN_PASSWORD", "Admin@2026")
            admin = Utilisateur(
                nom_complet="Administrateur",
                identifiant="admin@mutuelle.ci",
                mot_de_passe_hash=hasher_mot_de_passe(mot_de_passe_initial),
                role="admin",
                actif=True,
            )
            db.add(admin)
            db.commit()
    finally:
        db.close()


initialiser_admin_par_defaut()

app = FastAPI(title="Gestion de Mutuelle")

app.add_middleware(
    SessionMiddleware,
    secret_key=os.getenv("SECRET_KEY", "mutuelle-secret-key-a-changer-en-prod"),
    https_only=bool(os.getenv("SECURE_COOKIES", "").strip()),
    same_site=os.getenv("SESSION_SAMESITE", "lax"),
)


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    accept = request.headers.get("accept", "")
    if exc.status_code == 401 and "text/html" in accept:
        return RedirectResponse(url="/connexion", status_code=303)
    if exc.status_code == 403 and "text/html" in accept:
        referer = request.headers.get("referer") or "/dashboard"
        sep = "&" if "?" in referer else "?"
        return RedirectResponse(url=f"{referer}{sep}erreur=role", status_code=303)
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")

app.include_router(auth.router)
app.include_router(dashboard.router)
app.include_router(membres.router)
app.include_router(cotisations.router)
app.include_router(prestations.router)
app.include_router(evenements.router)
app.include_router(parametres.router)
app.include_router(caisse.router)
app.include_router(paiement_ligne.router)


@app.get("/")
def root(request: Request):
    if not request.session.get("user_id"):
        return RedirectResponse(url="/connexion", status_code=303)
    return RedirectResponse(url="/dashboard", status_code=303)
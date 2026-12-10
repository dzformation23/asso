from sqlalchemy import text
from database import Base, engine
import models  # noqa: F401 - indispensable pour enregistrer MouvementCaisse sur Base.metadata

with engine.begin() as conn:
    # Crée uniquement la table mouvements_caisse si elle n'existe pas encore
    models.MouvementCaisse.__table__.create(bind=conn, checkfirst=True)

    # Optionnel : si tu as aussi besoin d'ajouter evenement_id sur cotisations
    # conn.execute(text("ALTER TABLE cotisations ADD COLUMN evenement_id INTEGER REFERENCES evenements(id)"))

print("Table mouvements_caisse créée avec succès.")
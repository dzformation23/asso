import sys
import os
from a2wsgi import ASGIMiddleware

# Ajouter le dossier courant au chemin Python
sys.path.insert(0, os.path.dirname(__file__))

# Importer votre instance FastAPI (remplacez 'main' si votre fichier porte un autre nom)
from main import app

# Convertir l'application ASGI en WSGI pour Phusion Passenger
application = ASGIMiddleware(app)
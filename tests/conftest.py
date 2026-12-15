import os

# Empêche src.app de lancer la boucle de vérification des mises à jour (accès réseau) à l'import pendant les tests.
os.environ["PAT_UPDATE_CHECK"] = "0"
os.environ["PAT_AUTO"] = "0"

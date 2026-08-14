# SecureBank — lab perso (theme bancaire)

Site Flask simulant une banque en ligne : inscription, comptes courant/epargne,
virements (ponctuels et permanents), cartes bancaires, beneficiaires
enregistres, export de releve CSV, assistance client — les fonctionnalites
qu'on trouve dans un vrai espace client bancaire.

## Comptes de demonstration deja crees

Au premier lancement, 3 clients sont crees automatiquement avec un vrai
historique de transactions entre eux (pas de comptes vides) :

| Utilisateur | Mot de passe |
|---|---|
| `demo` | `Demo1234!` |
| `priya_sharma` | `Welcome2026!` |
| `rahul_mehta` | `Welcome2026!` |

Le compte `demo` a deja : 2 comptes (courant + epargne) avec plusieurs mois
d'historique, 2 beneficiaires enregistres, un virement permanent actif
(epargne automatique mensuelle), et une carte par compte. Tu peux bien sur
aussi t'inscrire toi-meme via `/register`, qui te cree un compte courant +
epargne avec 500 EUR chacun et une carte.

Contrairement au premier lab (NovaTech), celui-ci applique **des le depart**
les bonnes pratiques de base (mots de passe salaes, cle secrete aleatoire,
CSRF, cookies securises, pas de mode debug, en-tetes de securite,
verification d'appartenance des comptes). Pas de faille evidente plantee
expres, et pas de faille evidente laissee par negligence non plus cette
fois — donc il n'y a pas de "quick win" du style console de debug ou
mot de passe en clair. Ce qui reste a explorer, c'est plus fin : logique
metier, autorisations, comportements limites.

## Installation

```bash
cd securebank
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python3 app.py
```

Le site tourne sur http://127.0.0.1:5001 (port different de NovaTech pour
pouvoir faire tourner les deux en meme temps si tu veux).

## Comment tester (par toi-meme, sans indice)

Meme methodologie que sur NovaTech : recon (curl, whatweb, gobuster, nikto),
puis cartographie des fonctionnalites (inscription, virement, consultation
de compte), puis tentative d'exploitation.

Cette fois, les pistes evidentes (debug console, mot de passe faible,
CSRF absent) sont couvertes. Les familles de failles a chercher pour un
site de ce type, en general :

- **Autorisation** : est-ce qu'un utilisateur peut agir sur les donnees
  d'un autre (voir un compte qui n'est pas le sien, modifier un virement
  qui n'est pas le sien) en changeant juste un identifiant dans l'URL ou
  le formulaire ?
- **Logique metier** : est-ce que les validations cote serveur sont
  vraiment completes (montant negatif, montant avec plus de decimales
  que prevu, virement vers soi-meme, race condition si deux virements
  partent en meme temps du meme compte) ?
- **Enumeration** : est-ce que les messages d'erreur permettent de deviner
  si un nom d'utilisateur existe ou si un numero de compte est valide ?
- **Session** : la session expire-t-elle vraiment apres inactivite ? Le
  cookie est-il bien invalide apres deconnexion ?
- **Comportements limites sur les formulaires** : que se passe-t-il avec
  des valeurs extremes, des types inattendus, des caracteres speciaux
  dans le memo de virement ou le sujet du message d'assistance ?

Le but cette fois n'est pas de trouver "LA" faille evidente, mais de
pratiquer une methodologie de test plus systematique — teste chaque
fonctionnalite avec des entrees valides, invalides, et limites, et
observe ce que le serveur accepte ou refuse.

## Reset

Supprime `instance/bank.db` et `instance/secret_key.txt`, relance
`app.py` pour repartir de zero avec une nouvelle cle secrete.

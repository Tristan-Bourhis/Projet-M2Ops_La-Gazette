# Runbook : que faire quand une alerte arrive

Deux alertes réelles, définies en code (`infra/azure/alerts.bicep`, requêtes dans
`infra/azure/alerts/*.kql`), évaluées par Azure Monitor toutes les 30 minutes sur les
journaux des jobs. Elles arrivent **par e-mail** (groupe d'actions `gazette-equipe`) chez le
responsable de la semaine et son binôme (`docs/exploitation.md`) : depuis le 23/12,
`riad.boutria@efrei.net` et `tristan.bourhis@efrei.net`, toutes deux vérifiées. Un
`deploy.sh` doit être lancé avec
`ALERT_EMAILS='["riad.boutria@efrei.net","tristan.bourhis@efrei.net"]'`, sinon seule
l'adresse du budget reste destinataire.

| Alerte (règle Azure) | Gravité | Se déclenche quand | Destinataires | Silence après envoi |
|---|---|---|---|---|
| 1. `gazette-edition-non-publiee` | 1 (critique) | aucune édition publiée aujourd'hui, entre 7 h 30 et 12 h (Paris) | équipe (`alertEmails`) | 6 h |
| 2. `gazette-collecte-silencieuse` | 2 (erreur) | aucune source n'a répondu depuis 2 h | équipe (`alertEmails`) | 3 h |

Les alertes **ne se ferment pas toutes seules** : on les ferme à la main (portail → Moniteur
→ Alertes → l'alerte → « Changer l'état de l'utilisateur » → Fermée) **après** avoir suivi
ce runbook et noté l'incident dans `docs/journal.md`.

**Préparer le terminal** (Cloud Shell, Bash) : voir « Préparer le terminal » dans
`docs/exploitation.md` (clone, `DB_PASSWORD`, fonction `db`). Plus :

```sh
W=$(az monitor log-analytics workspace show -g gazette-prod -n gazette-logs --query customerId -o tsv)
logs() { az monitor log-analytics query -w "$W" -o table --analytics-query "$1"; }
```

## Alerte 1 : édition non publiée à 7 h 30

**Ce que ça veut dire** : les lecteurs voient encore l'édition d'hier. C'est la promesse de
la gazette (SLO « édition publiée avant 7 h 30 », `docs/supervision.md`).

**1. Le job de 7 h a-t-il tourné ?** (2 min)

```sh
az containerapp job execution list -n gazette-edition -g gazette-prod \
  --query "[0:3].{nom:name, statut:properties.status, debut:properties.startTime, fin:properties.endTime}" -o table
```

| Ce qu'on voit | Cause | Aller à |
|---|---|---|
| aucune exécution ce matin | planification cassée (cron, job supprimé, abonnement suspendu) | 2a |
| `Failed` | édition refusée par les contrôles, ou plantage | 2b |
| `Running` depuis longtemps | regroupement bloqué | 2c |
| `Succeeded` à 6 h UTC (été : 5 h) | publiée mais alerte quand même : l'URL ou les journaux | 2d |

**2a. Pas d'exécution.** Vérifier la planification et l'état de l'abonnement :

```sh
az containerapp job show -n gazette-edition -g gazette-prod \
  --query "{cron:properties.configuration.scheduleTriggerConfig.cronExpression, etat:properties.provisioningState}"
az account show --query "{abonnement:name, etat:state}"
```

Cron attendu : `0 5,6 * * *`. S'il a changé, relancer `infra/azure/deploy.sh` (jamais de
correction à la main). Puis relancer l'édition (étape 3).

**2b. `Failed`.** Lire pourquoi, dans la base puis dans les journaux de l'exécution :

```sh
db -c "SELECT id, statut, metriques->>'execution' AS execution,
       (SELECT string_agg(c->>'id', ', ') FROM jsonb_array_elements(controles) c
        WHERE NOT (c->>'ok')::boolean) AS refus
       FROM editions ORDER BY id DESC LIMIT 3;"
logs "ContainerAppConsoleLogs_CL | where TimeGenerated > ago(12h) and ContainerJobName_s == 'gazette-edition'
      | extend d = parse_json(Log_s) | where tostring(d.niveau) in ('ERROR', 'WARNING') or isnull(d)
      | project TimeGenerated, Log_s"
```

Chaque contrôle refusé a sa conduite à tenir dans le tableau « Édition refusée : que faire »
de `docs/exploitation.md` (E07 : modèle ; E04/E05 : collecte ; E06 : lenteur). Ne **jamais**
baisser un seuil pour faire passer une édition.

**2c. Bloqué.** Arrêter l'exécution, puis relancer (étape 3) :

```sh
az containerapp job stop -n gazette-edition -g gazette-prod --job-execution-name <nom>
```

**2d. Publiée.** Ouvrir https://gazettevvly5wbdxgfzg.z43.web.core.windows.net/ : si la date
du jour s'affiche, l'alerte est une fausse alerte (journaux arrivés en retard) : la fermer et
le noter au journal.

**3. Relancer l'édition** (une fois la cause corrigée) :

```sh
az containerapp job start -n gazette-edition-essai -g gazette-prod
```

L'essai ne vérifie pas l'heure limite (E06) : l'édition paraît en retard, mais elle paraît.
Vérifier ensuite avec la requête « L'édition a-t-elle paru » de `docs/exploitation.md`.

**4. Clore** : fermer l'alerte, écrire l'entrée du journal (heure de l'alerte, cause,
heure de publication réelle, ce qu'on a changé).

## Alerte 2 : collecte silencieuse depuis 2 h

**Ce que ça veut dire** : plus aucun article n'entre. Sans action, l'édition de demain sera
refusée (E04 : trop peu d'articles, E05 : trop peu de sources).

**1. Les collectes tournent-elles ?**

```sh
az containerapp job execution list -n gazette-collecte -g gazette-prod \
  --query "[0:6].{statut:properties.status, debut:properties.startTime}" -o table
```

| Ce qu'on voit | Cause | Action |
|---|---|---|
| aucune exécution depuis 2 h | planification cassée ou job suspendu | cron attendu `*/30 * * * *` ; `infra/azure/deploy.sh` |
| `Failed` à chaque passage | plantage (base injoignable, partage `/data`, image) | lire les journaux ci-dessous |
| `Succeeded` mais 0 réponse | toutes les sources en échec ou en sommeil (réseau sortant, flux déplacés) | statut des sources ci-dessous |

**2. Les journaux de la collecte :**

```sh
logs "ContainerAppConsoleLogs_CL | where TimeGenerated > ago(3h) and ContainerJobName_s == 'gazette-collecte'
      | extend d = parse_json(Log_s)
      | where tostring(d.evenement) in ('source', 'job_fin', 'source_mise_en_sommeil') or tostring(d.niveau) == 'ERROR'
      | project TimeGenerated, evenement = tostring(d.evenement), source = tostring(d.source),
                statut = tostring(d.statut), erreur = tostring(d.erreur)"
```

**3. L'état des sources en base :**

```sh
db -c "SELECT nom, actif, echecs_consecutifs, derniere_reussite FROM sources ORDER BY nom;"
```

Une source en sommeil se réveille comme indiqué dans « Réveiller une source en sommeil »
(`docs/exploitation.md`), après avoir vérifié son URL. Si **toutes** les sources échouent en
même temps, le problème est de notre côté (réseau, image) : pas du côté des journaux.

**4. Relancer une collecte tout de suite** (sans attendre les 30 min) :

```sh
az containerapp job start -n gazette-collecte -g gazette-prod
```

**5. Clore** : vérifier qu'une collecte a répondu (requête de l'étape 2), fermer l'alerte,
écrire l'entrée du journal.

## Changer les destinataires

Les adresses sont un paramètre du code, pas un réglage du portail :

```sh
az deployment group create -g gazette-prod -f infra/azure/alerts.bicep \
  -p alertEmails='["riad.boutria@efrei.net","tristan.bourhis@efrei.net"]'
```

**Obligatoire ensuite** : chaque nouvelle adresse reçoit « Action required: Verify your
email for Azure Monitor action group ». Cliquer sur « Verify my email » et entrer le code
**dans les 30 minutes**. Sans ça, Azure **n'envoie aucune alerte** à cette adresse, sans
erreur (cause de la panne du 22/12, `docs/supervision.md`). Code expiré : retirer puis
remettre l'adresse pour en recevoir un nouveau :

```sh
az monitor action-group update -g gazette-prod -n gazette-equipe --remove-action email-0 -o none
az monitor action-group update -g gazette-prod -n gazette-equipe \
  --add-action email email-0 riad.boutria@efrei.net usecommonalertschema -o none
```

Puis **tester la chaîne de bout en bout** (le bouton de test du portail est refusé sur
Azure for Students) : une alerte qui se déclenche toujours, à supprimer après le mail
(≈ 7 min mesurées le 23/12) :

```sh
WS_ID=$(az monitor log-analytics workspace show -g gazette-prod -n gazette-logs --query id -o tsv)
AG=$(az monitor action-group show -g gazette-prod -n gazette-equipe --query id -o tsv)
az monitor scheduled-query create -g gazette-prod -n gazette-test-notification \
  --scopes "$WS_ID" --condition "count 'Q' > 0" --condition-query Q="print test=1" \
  --evaluation-frequency 5m --window-size 5m --severity 4 --action-groups "$AG" -o none
# … mail « Fired: Sev4 … gazette-test-notification » reçu, puis :
az monitor scheduled-query delete -g gazette-prod -n gazette-test-notification --yes
```

Voir si une alerte s'est déclenchée, même sans mail :

```sh
az graph query -q "alertsmanagementresources | where type =~ 'microsoft.alertsmanagement/alerts'
  | project regle = tostring(properties.essentials.alertRule),
            debut = tostring(properties.essentials.startDateTime)" -o table
```

## Tester une alerte

L'alerte 2 s'est déclenchée pour de vrai pendant la panne simulée du 22/12 (détection en
2 h 13, `docs/supervision.md`) ; la notification a été prouvée le 23/12 par l'alerte de test
ci-dessus. L'alerte 1 se déclenchera de la même façon le premier matin sans édition ; sa
requête a été vérifiée sur une vraie édition publiée (`python3 bin/check-dashboard`). État
des règles :

```sh
az monitor scheduled-query list -g gazette-prod \
  --query "[].{regle:name, active:enabled, frequence:evaluationFrequency}" -o table
```

# Experimentation API (via `flagsmith api`)

All paths are under `api/v1/environments/<env_key>/`. Send bodies with `--input -` from stdin.

| Purpose | Method + path | Body |
|---|---|---|
| Warehouse check | `GET warehouse-connections/` | none (empty = managed warehouse on Cloud) |
| Create metric | `POST experiment-metrics/` | `{"name","aggregation":"occurrence","direction":"up","definition":{"version":1,"event":"signup"}}` |
| Create experiment | `POST experiments/` | `{"feature":<id>,"name","hypothesis","metrics":[{"metric":<id>,"expected_direction":"increase"}],"experiment_rollout":{"enabled":true,"rollout_percentage":100,"feature_state_value":{"type":"string","value":"control"},"multivariate_feature_state_values":[{"multivariate_feature_option":<variant id>,"percentage_allocation":50}]}}` |
| Start | `POST experiments/<id>/start/` | `{}` (locks the flag, enables the rollout) |
| Pause | `POST experiments/<id>/pause/` | `{}` |
| Re-split a live test | `PATCH experiments/<id>/rollout/` | same shape as `experiment_rollout` |
| Exposures | `GET experiments/<id>/exposures/` · `POST experiments/<id>/exposures/refresh/` | |
| Results | `GET experiments/<id>/results/` · `POST experiments/<id>/results/refresh/` (once / 5 min, 429 otherwise) | |
| **Ship** | `POST experiments/<id>/complete/` | `{"rollout_decision":"variant","rollout_variant":<variant id>}` or `"control"` / `"disable"` |

The results payload is `results.payload` = `{srm_p_value, metrics:[{metric_id, variants:{key:{n,sum,sum_squares}}, inference:{key:{lift,ci_low,ci_high,chance_to_win}|null}}]}`.
Only one non-completed experiment can exist per flag (409 otherwise).

Token-cheap one-liners:
```bash
flagsmith api api/v1/environments/$ENV/experiments/$ID/results/ \
  --jq '.results.payload.metrics[0].inference | to_entries | map(select(.value)) | map({k:.key,p:.value.chance_to_win,lift:.value.lift})'
flagsmith feature get $F --jq '.multivariate_options | map({key,id})'
```

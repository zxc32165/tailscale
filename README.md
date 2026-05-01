# JoséObesoDados

Servidor centralizado de captura de WebSocket de plataformas de crash game.

**Objetivo:** rodar 1 servidor leve que escuta as N plataformas via WS direto
(sem Chrome) e expõe os eventos agregados pra um cliente local consumir.

## Status atual

- [x] Fase 0: estrutura inicial
- [ ] Fase 1: listener individual (validar LightCapture)
- [ ] Fase 2: multi-listener com classificação
- [ ] Fase 3: hub + servidor FastAPI/WS
- [ ] Fase 4: resiliência (watchdog/metrics)
- [ ] Fase 5: cliente no bot (TipMinerClient)

## Estrutura

```
jose_obeso_dados/
├── README.md
├── requirements.txt
├── test_one.py          # Fase 1
├── multi_test.py        # Fase 2
├── server.py            # Fase 3 — entry point
├── core/
│   ├── listener.py      # wrapper sobre LightCapture
│   ├── hub.py           # agrega events
│   ├── publisher.py     # servidor FastAPI
│   └── config.py        # carrega plataformas
└── logs/
    └── jose.log
```

## Como rodar

```bash
# Fase 1 — testar 1 plataforma
python -m jose_obeso_dados.test_one brabet

# Fase 2 — testar todas
python -m jose_obeso_dados.multi_test

# Fase 3 — servidor completo
python -m jose_obeso_dados.server
```

Servidor (Fase 3) expõe em `http://localhost:9000`:
- `GET /status` — saúde de cada plataforma
- `WS /feed` — stream de events de todas
- `WS /feed/{platform}` — stream filtrado por plataforma
- `GET /history/{platform}?n=20` — últimos N rounds

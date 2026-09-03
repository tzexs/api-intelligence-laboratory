# DCS Data Platform — API & Protocol Documentation

## 1. Open Charge Map — API

**Essa é uma API REST de verdade e tem OpenAPI.**

- **Documentação oficial:** [Open Charge Map API Documentation](https://www.openchargemap.org/develop/api)
- **Base URL:** `https://api.openchargemap.io/v3`
- **Especificação:** OpenAPI v3.1
- **Formato:** JSON
- **Autenticação:** API Key
- **Endpoint principal:** `/poi`

A própria documentação disponibiliza a definição OpenAPI e lista os schemas, endpoints e parâmetros.

**Essa eu colocaria como a primeira para implementarmos.**

---

## 2. ENTSO-E Transparency API

Aqui temos uma **REST API oficial de dados de energia**.

- **Portal oficial:** [ENTSO-E Transparency Platform](https://transparency.entsoe.eu/)
- **Documentação / Web API:** [ENTSO-E RESTful API Documentation](https://transparency.entsoe.eu/content/static_content/download?path=%2FStatic%20content%2Fweb%20api%2FRestfulAPI_IG.pdf)
- **Autenticação:** Security Token
- **Formato:** XML por padrão em várias operações; existem diferentes representações conforme o endpoint
- **Tipo:** REST/Web API

**Importante:** para usar a Web API, você precisa registrar uma conta e obter o security token.

Estrutura sugerida:

```text
entsoe/
├── documentation/
│   └── restful_api_guide.pdf
├── schemas/
└── config/
    └── token.env
```

---

## 3. Elexon Insights API

Essa é **excelente para o laboratório** porque a documentação oficial entrega especificações em formatos que podemos usar diretamente.

- **Developer Portal oficial:** [Elexon Insights API Developer Portal](https://developer.data.elexon.co.uk/)
- **Formato da documentação:** JSON, YAML e WADL
- **Autenticação:** nenhuma
- **Formato dos dados:** JSON, XML ou CSV
- **Tipo:** REST

A Elexon disponibiliza definições padrão das APIs em **JSON, YAML e WADL**.

Isso é perfeito para o projeto porque podemos pegar a especificação e gerar clients ou utilizá-la para entender automaticamente endpoints, parâmetros e schemas.

---

## 4. OCPI 2.3.0

Essa é talvez a documentação **mais interessante para o domínio de EV charging**.

- **OpenAPI oficial:** [OCPI 2.3.0 — OpenAPI Documentation](https://ocpi.github.io/openapi-specification/ocpi/2.3.0/)
- **CPO Interface:** [OCPI 2.3.0 — CPO Interface](https://ocpi.github.io/openapi-specification/ocpi/2.3.0/roles/cpo-interface.html)
- **MSP Interface:** [OCPI 2.3.0 — MSP Interface](https://ocpi.github.io/openapi-specification/ocpi/2.3.0/roles/msp-interface.html)

A documentação está estruturada como **OpenAPI**, com endpoints, schemas, authorization, exemplos de request/response etc.

### Módulos

```text
Credentials
Versions
Locations
Sessions
CDRs
Tariffs
Tokens
Commands
Charging Profiles
Bookings
Payments
HubClientInfo
```

### OCPI CDR

CDR não é uma API separada.

É o módulo:

```text
OCPI
 └── CDRs
```

**CDR = Charge Detail Record.**

É especialmente importante para o projeto da DCS porque representa a transação de charging:

```text
Charging session
       ↓
     CDR
       ↓
energia consumida
tempo
tarifa
localização
EVSE
custos
```

---

## 5. OCPP

Aqui muda completamente o formato.

OCPP não é uma REST API. É um **protocolo de comunicação entre Charging Station e CSMS**.

Fontes oficiais da **Open Charge Alliance**:

- **Página oficial:** [OCPP Protocols — Open Charge Alliance](https://openchargealliance.org/protocols/ocpp-protocols/)
- **Downloads oficiais:** [Download OCPP Specifications](https://openchargealliance.org/download-ocpp/)

Versões disponíveis incluem:

- OCPP 1.6
- OCPP 2.0.1
- OCPP 2.1

Para o projeto, a recomendação inicial é trabalhar com:

**OCPP 2.0.1**

e deixar 2.1 para depois.

---

## 6. OpenStreetMap → Overpass API

Para o nosso caso, é melhor usar a **Overpass API** do que a API principal de edição do OpenStreetMap.

A Overpass API é somente leitura e é otimizada para consumidores que querem consultar subconjuntos dos dados do OpenStreetMap.

- **Documentação oficial:** [Overpass API — OpenStreetMap Wiki](https://wiki.openstreetmap.org/wiki/Overpass_API)
- **Linguagem:** Overpass QL
- **Formato:** JSON, XML etc.
- **Autenticação:** não
- **Tipo:** query API

Endpoint público de exemplo:

```text
POST https://overpass-api.de/api/interpreter
```

Uso interessante para o projeto:

> "Me dê todos os charging stations em determinada área."

Isso permite cruzar:

```text
Open Charge Map
        +
OpenStreetMap
        ↓
Charging infrastructure dataset
```

---

## 7. Open-Meteo

Essa é provavelmente a documentação mais simples de todas.

- **Documentação oficial:** [Open-Meteo API Documentation](https://open-meteo.com/en/docs)
- **Site oficial:** [Open-Meteo](https://open-meteo.com/)
- **Formato:** JSON
- **Autenticação:** nenhuma
- **Método:** GET

Endpoint principal:

```text
/v1/forecast
```

Recebe latitude, longitude, variáveis meteorológicas etc. e retorna previsão horária em JSON.

Uso interessante para o projeto:

```text
Solar production
       +
Weather
       +
Energy price
       +
EV charging demand
       ↓
   DCS dataset
```

---

## 8. SMARD / Bundesnetzagentur

Essa é outra **muito boa para Data Engineering**, principalmente por estar relacionada ao mercado elétrico alemão.

- **OpenAPI oficial:** [SMARD / Bundesnetzagentur OpenAPI Documentation](https://smard.api.bund.dev/)
- **Formato:** JSON
- **Especificação:** OpenAPI 3
- **Autenticação:** nenhuma

A documentação apresenta a especificação OpenAPI e endpoints como:

```text
GET /chart_data/{filter}/{region}/index_{resolution}.json

GET /chart_data/{filter}/{region}/
    {filterCopy}_{regionCopy}_{resolution}_{timestamp}.json

GET /table_data/{filter}/{region}/
    {filterCopy}_{regionCopy}_quarterhour_{timestamp}.json
```

---

# Estrutura de documentação do projeto

Eu organizaria a pasta assim:

```text
dcs-data-platform/
│
├── docs/
│   │
│   ├── open-charge-map/
│   │   └── openapi.yaml
│   │
│   ├── entsoe/
│   │   └── restful-api-guide.pdf
│   │
│   ├── elexon/
│   │   ├── openapi.json
│   │   ├── openapi.yaml
│   │   └── wadl.xml
│   │
│   ├── ocpi/
│   │   ├── 2.3.0/
│   │   ├── locations/
│   │   ├── sessions/
│   │   ├── cdrs/
│   │   └── tariffs/
│   │
│   ├── ocpp/
│   │   └── 2.0.1/
│   │
│   ├── openstreetmap/
│   │   └── overpass/
│   │
│   ├── open-meteo/
│   │   └── api-docs
│   │
│   └── smard/
│       └── openapi.yaml
```

# Prioridade para começar

## 1. Open Charge Map 🔌

**API Key + REST + EV charging**

Praticar:

- API Key
- REST
- filtros
- paginação
- nested JSON
- rate limits
- ingestão incremental

## 2. Elexon ⚡

**OpenAPI JSON/YAML + energia + sem autenticação**

Praticar:

- API sem autenticação
- OpenAPI
- séries temporais
- histórico
- backfill

## 3. SMARD 🇩🇪

**OpenAPI + JSON + energia alemã**

Praticar:

- OpenAPI
- JSON
- séries temporais
- dados do mercado elétrico alemão

## 4. ENTSO-E 🇪🇺

**Token + energia europeia + séries temporais**

Praticar:

- autenticação
- tokens
- séries temporais
- queries por período
- grandes volumes
- incremental loading

## 5. Open-Meteo 🌦️

**API simples para enriquecimento**

Praticar:

- REST
- parâmetros
- séries temporais
- enriquecimento de dados

## 6. OpenStreetMap / Overpass 🗺️

**Geospatial enrichment**

Praticar:

- queries geográficas
- JSON
- filtros espaciais
- enriquecimento de charging infrastructure

## 7. OCPI 🔌

**Protocolo real de CPO/eMSP + Sessions/CDRs**

Praticar:

- Locations
- Sessions
- CDRs
- Tariffs
- Tokens
- integração CPO ↔ eMSP

## 8. OCPP ⚡🚗

**Protocolo charger ↔ CSMS**

Praticar:

- charging station communication
- eventos
- sessões
- meter values
- Start/Stop
- comunicação em tempo real

---

# Visão geral da arquitetura futura

A ideia é começar com **dados reais + APIs autenticadas + APIs abertas + OpenAPI + protocolos reais do mercado de EV charging**.

```text
                DCS Data Platform
                         │
       ┌─────────────────┼─────────────────┐
       │                 │                 │
       ▼                 ▼                 ▼
  REST APIs          Protocols        Geospatial
       │                 │                 │
       ├─ OCM            ├─ OCPI          └─ OSM
       ├─ Elexon         └─ OCPP
       ├─ SMARD
       ├─ ENTSO-E
       └─ Open-Meteo
       │
       ▼
    INGESTION
       │
       ▼
  NORMALIZATION
       │
       ▼
   DCS DATA MODEL
       │
       ▼
  ┌────┴────┐
  │         │
  ▼         ▼
Analytics  Future Streaming
              │
              ▼
            Kafka
```

A diferença importante é que **Kafka não é o objetivo inicial**. Ele pode entrar depois, quando houver um caso real para eventos de charging/session/CDR.

O objetivo inicial é construir uma plataforma capaz de integrar **fontes heterogêneas de energia e mobilidade elétrica** de maneira confiável.

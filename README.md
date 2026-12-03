# Quinta da Cerca — gestão da exploração

Aplicação web feita para uso real na **Quinta da Cerca**, uma exploração de framboesas em Nelas (Dão). Junta num só sítio o que antes estava em papel e folhas de cálculo: as horas de quem trabalha na quinta, os pagamentos semanais, a colheita e o stock de adubos e fitofármacos.

Corre num portátil na quinta e abre-se também no telemóvel, pela rede wifi local, em HTTPS.

## Funcionalidades

**Pessoal e pagamentos**
- Registo de horas e minutos trabalhados, para várias pessoas de uma vez
- Cálculo automático do valor a pagar, com a taxa horária de cada ano
- Pagamentos por semana, com marcação de "pago" e data de pagamento
- Relatório semanal (geral e por pessoa) e exportação em PDF
- Totais de horas por pessoa e por ano

**Colheita**
- Registo dos quilos colhidos por dia e por local (ex.: Estufa 1)
- Totais por local

**Stocks**
- Produtos com unidade, embalagem (saco, bidão…), quantidade mínima e preço
- Entradas (compras) e saídas (aplicações), com histórico
- Valor do stock calculado a partir do preço da embalagem
- Alerta no telemóvel quando um produto fica abaixo do mínimo (via [ntfy](https://ntfy.sh))
- Exportação do inventário em PDF

## Tecnologias

- **Python 3** com **Flask**
- **SQLAlchemy** (Flask-SQLAlchemy) — SQLite por omissão, PostgreSQL opcional
- **Jinja2**, **Bootstrap 5** e CSS próprio, pensado para telemóvel
- **ReportLab** para os relatórios em PDF
- **python-dotenv** para a configuração

## Estrutura

```
app.py            rotas, regras de negócio e geração de PDF
models.py         modelos: Registro, Pagamento, Colheita, Produto, Consumo
extensions.py     instância do SQLAlchemy
templates/        páginas Jinja2 (base.html + uma por secção)
static/           CSS e imagens
migrate_db.py     migração de dados entre bases de dados
analyze_hours.py  script de linha de comandos com totais de horas
```

## Como correr

```bash
git clone https://github.com/xico-correia/quinta-da-cerca.git
cd quinta-da-cerca
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # e ajustar os valores
python app.py
```

Abrir em `http://localhost:8080`. A base de dados SQLite é criada automaticamente na primeira execução.

### No telemóvel (HTTPS na rede local)

Gerar um certificado próprio na pasta `certificados/` (`quinta.crt` e `quinta.key`) e arrancar com:

```bash
python app.py --https
```

A app fica em `https://<nome-do-computador>.local:8443`.

## Configuração (`.env`)

| Variável | Para quê |
|---|---|
| `SECRET_KEY` | chave das sessões do Flask |
| `DATABASE_URL` | ligação à base de dados (SQLite por omissão) |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | alternativa para PostgreSQL |
| `NTFY_TOPIC` | tópico do ntfy para os alertas de stock (opcional) |

Os dados reais da quinta, o `.env` e os certificados não estão no repositório.

## Autor

Francisco Correia

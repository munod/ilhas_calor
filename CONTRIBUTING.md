# Contribuindo

Obrigado pelo interesse em melhorar o mapa de ilhas de calor do Rio de Janeiro. Este guia cobre
o fluxo de desenvolvimento, os padrões do projeto e os cuidados com dados e segredos.

## Configuração do ambiente

```bash
git clone git@github.com:munod/ilhas_calor.git
cd ilhas_calor
uv sync
cp .env.example .env && chmod 600 .env   # opcional: chaves de REDEMET/INMET
cd web && npm ci && cd ..
uv run ilhas dem                          # opcional: regenerar o DEM versionado
uv run ilhas build                        # gera data/processed (não versionado)
cd web && npm run build && cd ..
```

Para desenvolver o frontend com recarga rápida, rode `uv run ilhas serve` e
`cd web && npm run dev` em terminais separados. A página fica em `http://localhost:5173` e o
Vite encaminha `/api` para `8765`.

## Antes de abrir um pull request

```bash
uv run ruff check src tests
uv run pytest -q
cd web && npm run typecheck && npm run build
```

- Mantenha ou aumente a cobertura dos comportamentos alterados. Fontes novas devem ter testes
  com `httpx.MockTransport` e fixtures inline, sem chamadas de rede reais na suíte.
- Atualize a documentação afetada: `README.md`, `docs/ARQUITETURA.md`, `docs/METODOLOGIA.md`,
  `docs/OPERACAO.md`, `docs/API.md` e `docs/FONTES.md`.
- Registre mudanças visíveis ao usuário em [`CHANGELOG.md`](CHANGELOG.md), na seção
  `[Não lançado]`.
- Mudanças incompatíveis no manifesto/API exigem incremento de `schema_version` e ajuste do
  frontend e de `docs/API.md`.

## Padrões de código

- **Python 3.11+**, tipagem estática gradual, `ruff` (linha 110, regras E/F/I/UP/B).
- **Frontend:** TypeScript estrito (`strict`, `noUnusedLocals`, `noUnusedParameters`). Sem
  framework de UI; o DOM é manipulado em `web/src/main.ts` e o mapa em `web/src/map.ts`.
- **Idioma:** código e nomes técnicos em inglês quando natural; textos de interface, mensagens
  de erro, documentação e comentários explicativos em português.
- **Formatação:** números exibidos com `Intl.NumberFormat('pt-BR')`; use os helpers de
  `format.ts` no frontend.
- **Acessibilidade:** todo controle novo precisa de nome acessível, foco visível e estado
  (`aria-pressed`, `aria-label` etc.) coerente.

## Commits e branches

- Commits pequenos e coesos, com mensagens no padrão
  [Conventional Commits](https://www.conventionalcommits.org/pt-br/v1.0.0/):
  `feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`, `perf:`.
- Exemplos: `feat(pipeline): adiciona correção altimétrica com SRTM`,
  `docs: detalha regras de sincronização`, `fix(web): corrige rótulo de anomalia`.
- Prefira branches curtas a partir de `main` (`feat/nome-curto`) e abra pull request com resumo
  do que mudou, como testar e limitações conhecidas.
- Não reescreva histórico de `main` já publicado sem combinar com o mantenedor.

## Dados, segredos e licenças

- **Nunca** faça commit de `.env`, chaves (`REDEMET_API_KEY`, `INMET_TOKEN`), `data/sensors.csv`
  com dados privados, nem de caches/artefatos (`data/raw`, `data/processed`, `web/dist`,
  `.venv`, `node_modules`).
- Ao adicionar uma fonte, registre URL, licença, termos de uso, limites e método de obtenção em
  `docs/FONTES.md` e no bloco `SOURCES` do pipeline. Não contorne autenticação, captcha ou
  desafios anti-bot.
- Dados de referência em `data/reference/` devem trazer fonte, licença e data no JSON de
  metadados. O DEM tem checksum em `rio_dem_250m_meta.json`; se regenerado, anexe o novo
  arquivo e metadados no mesmo commit.
- Sensores de demonstração devem continuar claramente marcados (`is_demo`, `source="demo"`,
  avisos e popup). Nunca os apresente como medições reais.

## Checklist de revisão

- [ ] Testes, lint e build passam.
- [ ] Comportamento novo coberto por testes (incluindo casos de falha/fallback).
- [ ] Documentação e changelog atualizados.
- [ ] Nenhum segredo, cache ou artefato gerado incluído no diff.
- [ ] Capturas de tela atualizadas em `docs/screenshots/` se a interface mudou.
- [ ] Compatibilidade do manifesto/API verificada (ou `schema_version` incrementado).

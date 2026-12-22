# Codex no Ecossistema LICEU 6.0

Estas regras são obrigatórias em todo o repositório. Ao trabalhar em paralelo com o Claude Code, verifique as alterações em andamento e preserve o trabalho dos demais agentes.

## 1. Fronteira de atuação

- Atue exclusivamente na camada de dados (PostgreSQL, SQL e ETL), em testes unitários isolados, na atualização de versões de dependências e em workflows de CI/CD.
- Só altere regras centrais de negócio ou a orquestração dos monólitos mediante solicitação explícita do usuário. Limite a mudança ao escopo autorizado.

## 2. Rigor epistêmico (Genoma)

- Só declare uma capacidade pronta após executar testes automatizados que comprovem seu funcionamento e obter aprovação nesses testes.
- Nunca fabrique eventos nem crie dados sintéticos para produção.
- Nunca edite snapshots derivados manualmente. Regenere-os pelo processo oficial a partir das fontes de origem.

## 3. Segurança e privacidade

- Nunca inclua dados reais de clientes em scripts, seeds ou logs.
- Nunca exponha tokens, chaves ou variáveis de ambiente, inclusive em mensagens de erro, saídas de testes e relatórios de CI/CD.

## 4. Protocolo e governança

- Respeite a separação de responsabilidades entre os 15 monólitos soberanos. Preserve os limites de cada domínio e os contratos de integração.
- Mantenha a compatibilidade com o Protocolo v0.34.0.

## 5. Fluxo Git

- Trabalhe sempre em uma branch isolada por tarefa com o prefixo `codex/`, como `codex/postgres-schema` ou `codex/s9-tests`.
- Antes de concluir, execute e valide todos os testes existentes. Informe os comandos executados e os resultados. Se algum teste falhar ou não puder ser executado, registre a pendência e mantenha a validação em aberto.

## 6. Pino do kit e arquivos cobertos por prova

Vale para todo agente, Codex ou Claude Code.

- Antes de editar, liste as PRs abertas do repositório. Se houver arquivo em comum, registre a sobreposição na PR afetada e não edite até combinar a ordem.
- Só um agente por vez muda o pino do `liceu-protocol`. Se já houver PR aberta com essa mudança, contribua nela e não abra outra.
- Antes de mudar um arquivo, confira se ele aparece em `mechanism.paths` do `provas.json` do [manifesto público](https://github.com/laverssiera/liceu-genome-manifesto). Se aparecer, a mudança exige prova sucessora no Genoma, com o teste executado de novo na CI.
- A ordem é: suíte do Genoma, PR no Genoma, publicação do manifesto, merge do Genoma e, por último, merge no repositório do arquivo. A publicação e os merges dependem de autorização do responsável.
- Ao publicar `provas.json`, regenere também o `estado.json` com `scripts/gerar_estado.py`, na mesma publicação.
- Nunca altere o hash de uma prova existente nem enfraqueça a checagem de superfície para obter resultado verde.

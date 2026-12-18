# ReFIRE | Servidor experimental 1 × 1

Prova de conceito independente do APK. Sem coleta de dados permanentes, recompensas, bots, mapa 3D ou integração com a fila ranqueada. As salas são temporárias e encerram ao desconectar. O limite de sessão é de 15 minutos.

Use Python 3.12 ou superior. Instale com `pip install -r requirements.txt`. Rode os testes com `python -m unittest -v` e inicie com `python server.py`.

No Render, escolha Web Service, Python, plano Free, verificação em /healthz e os mesmos comandos de instalação e inicialização. Configure FIREBASE_PROJECT_ID com o identificador do projeto Firebase antes de iniciar o servidor. A verificação de assinatura do token usa as chaves públicas do Google. Nunca envie arquivos de conta de serviço ao repositório.

## Protocolo experimental

Use WebSocket seguro em /v1/play. A primeira mensagem JSON deve conter op=create ou op=join e o token de ID do Firebase em token. Para entrar, inclua code com o código da sala retornado ao criador. Cada conta ocupa uma vaga. As mensagens room devolvem code e slot.

Após a segunda entrada, envie op=move com x e z de direção e yaw em radianos. Envie op=fire para atirar. O servidor calcula o movimento horizontal e os acertos simplificados em um campo plano sem obstáculos. Cada mensagem state contém started, winner e players, uma lista de vetores [slot,x,z,yaw,hp]. O vencedor é zero enquanto o duelo está em andamento.

O teste automatizado usa duas conexões reais locais com identidades simuladas. Não valida o login em produção.

Se a autenticação falhar, o servidor envia {"op":"error","code":4001} antes de fechar a conexão com código 4001. O cliente não deve registrar nem exibir tokens.

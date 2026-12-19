# ReFIRE BR v2

Servidor experimental de Battle Royale com filas separadas por formato e modo casual ou ranqueado. Solo tem 45 vagas, Duo tem 24 equipes de dois e Squad tem 12 equipes de quatro. O primeiro participante abre uma janela de 30 segundos. Ao lotar, a partida começa de imediato. O servidor preenche as vagas restantes com bots no fim da janela. Sair da fila vazia cancela a contagem.

Python 3.12 ou superior. Instale com `pip install -r requirements.txt`. Configure FIREBASE_PROJECT_ID e inicie com `python server.py`. No Render, use uma única instância, verificação em /healthz, porta definida por PORT. Nunca publique credenciais. Testes locais com identidades simuladas via `python -m unittest -v`.

O cliente abre WSS em /v2/br e envia op=queue, mode=casual ou ranked, name e um token de ID Firebase em token. A partida recebe semente comum, identificador de jogador e nomes. O servidor envia posições próximas a 8 Hz, cuida dos bots, zona, dano, eliminações e posição final. navigation.gz contém uma grade de navegação de 641 × 641 alturas em décimos de metro com células bloqueadas, derivada do mapa para a IA.

Limites de proteção de recursos de 96 sessões autenticadas e 6 salas simultâneas. Esses tetos não garantem capacidade ou latência no plano gratuito. Salas em memória, sem reconexão. Reinicializações encerram as partidas. O cliente ainda informa acertos, posição, equipamento e uso de itens. A validação é parcial. A pontuação usa o fluxo de perfil do jogo. Não usar para competições com prêmios.


Para equipes, envie width igual a 2 ou 4 e party com os UIDs do grupo incluindo o seu. Cada participante precisa se autenticar e confirmar a mesma lista no mesmo formato e modo em até 90 segundos. O grupo entra junto na fila de 30 segundos. Vagas no time são preenchidas por outras pessoas ou bots. Cancelar antes do início retira todo o grupo. O servidor ignora fogo amigo e permite acompanhar um aliado após morrer. O resultado final traz team_stats por slot, incluindo os membros eliminados antes do fim. Sem reanimação. O protocolo anterior de Solo permanece disponível.

Voz opcional em partida com voice=true. O servidor encaminha blocos de 40 ms de PCM mono 12 kHz entre conexões autenticadas da mesma equipe, incluindo espectadores aliados. O servidor identifica o remetente pelo slot e não grava o áudio. A mensagem mute com ids controla os slots que cada cliente deixa de receber.

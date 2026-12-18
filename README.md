# ReFIRE BR v2

Servidor experimental de Battle Royale solo. Filas independentes casual e ranked, lotação de 45 participantes por sala. O primeiro participante abre uma janela de 30 segundos. Ao lotar, a partida começa de imediato. O servidor preenche as vagas restantes com bots no fim da janela. Sair da fila vazia cancela a contagem.

Python 3.12 ou superior. Instale com `pip install -r requirements.txt`. Configure FIREBASE_PROJECT_ID e inicie com `python server.py`. No Render, use uma única instância, verificação em /healthz, porta definida por PORT. Nunca publique credenciais. Testes locais com identidades simuladas via `python -m unittest -v`.

O cliente abre WSS em /v2/br e envia op=queue, mode=casual ou ranked, name e um token de ID Firebase em token. A partida recebe semente comum, identificador de jogador e nomes. O servidor envia posições próximas a 8 Hz, cuida dos bots, zona, dano, eliminações e posição final. navigation.gz contém uma grade de navegação de 641 × 641 alturas em décimos de metro com células bloqueadas, derivada do mapa para a IA.

Limites de proteção de recursos de 90 sessões autenticadas e 4 salas simultâneas. Esses tetos não garantem capacidade ou latência no plano gratuito. Salas em memória, sem reconexão. Reinicializações encerram as partidas. O cliente ainda informa acertos, posição, equipamento e uso de itens. A validação é parcial. A pontuação usa o fluxo de perfil do jogo. Não usar para competições com prêmios.

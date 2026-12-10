-- Alertas no Telegram.
--
-- O canal guarda o token do bot (cifrado em secret_enc) e o chat (grupo) que recebe
-- os alarmes em target. O grupo é ligado pelo link "adicionar ao grupo" do bot, que
-- manda "/start <telegram_connect_code>" no grupo escolhido: só quem vê o código na
-- Lumio consegue apontar os alarmes (com nome e telefone de cliente) para um grupo.
--
-- O botão "Assumir" da mensagem precisa saber quem clicou: cada usuário vincula o
-- próprio Telegram em Minha conta (link do bot com "/start <telegram_link_code>").

ALTER TABLE notification_channels DROP CONSTRAINT notification_channels_type_check;
ALTER TABLE notification_channels ADD CONSTRAINT notification_channels_type_check
    CHECK (type IN ('email', 'webhook', 'telegram'));
ALTER TABLE notification_channels
    ADD COLUMN telegram_bot           text,      -- @usuario do bot (sem @)
    ADD COLUMN telegram_chat_title    text,      -- nome do grupo ligado
    ADD COLUMN telegram_connect_code  text,      -- código para ligar o grupo
    ADD COLUMN telegram_offset        bigint NOT NULL DEFAULT 0;   -- último update lido (getUpdates)
-- o mesmo bot em dois canais disputaria as atualizações do Telegram
CREATE UNIQUE INDEX notification_channels_telegram_bot_idx ON notification_channels (telegram_bot)
    WHERE type = 'telegram';

-- mensagem enviada (Telegram: id da mensagem) para responder a ela quando normalizar
ALTER TABLE notifications ADD COLUMN external_id text;

ALTER TABLE users
    ADD COLUMN telegram_user_id       bigint,
    ADD COLUMN telegram_name          text,
    ADD COLUMN telegram_link_code     text,
    ADD COLUMN telegram_link_expires  timestamptz;
CREATE UNIQUE INDEX users_telegram_idx ON users (tenant_id, telegram_user_id) WHERE telegram_user_id IS NOT NULL;
CREATE UNIQUE INDEX users_telegram_code_idx ON users (telegram_link_code) WHERE telegram_link_code IS NOT NULL;

-- o notificador assume o chamado pelo botão do Telegram: grava na linha do tempo
GRANT INSERT ON alarm_events TO lumio_system;
GRANT INSERT ON audit_log TO lumio_system;

-- Disable OpenWA accounts in a neutralized database copy.
UPDATE whatsapp_account
   SET active = false,
       openwa_api_key = NULL,
       openwa_webhook_secret = NULL,
       openwa_webhook_id = NULL,
       openwa_status = 'neutralized'
 WHERE wa_provider = 'openwa';

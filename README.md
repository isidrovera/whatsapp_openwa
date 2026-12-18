# WhatsApp - OpenWA | Copier Company S.A.C.

Extensión para el WhatsApp Enterprise de Odoo. Mantiene Meta Cloud API como proveedor predeterminado y permite cuentas OpenWA adicionales. No contiene ni modifica archivos Enterprise. Se basa en los 80 archivos entregados, cuyo manifest no indica la versión de Odoo. Requiere las firmas de los métodos de dichos archivos, incluido _send_with_identifier y WhatsAppApi; no se afirma compatibilidad universal con cualquier revisión de 19/20.

## Instalación (primero en una base de pruebas)
1. Hacer copia de seguridad de PostgreSQL y filestore. No conectar una sesión productiva a una base clonada.
2. Descomprimir el ZIP. Copiar la carpeta whatsapp_openwa completa a /srv/odoo/copiercompany-odoo19/custom-addons/ (o al directorio de addons de Odoo 20 si corresponde a los archivos base). No anidar dos carpetas con el mismo nombre.
3. Verificar que el directorio pertenece a addons_path; reiniciar únicamente el servicio de Odoo correspondiente. Se requiere el módulo Enterprise original whatsapp instalado o disponible y requests en su Python.
4. Activar modo desarrollador → Aplicaciones → Actualizar lista → buscar «WhatsApp - OpenWA» → instalar. Reiniciar los workers después de instalar.
5. WhatsApp → Configuración → Nueva cuenta OpenWA. Usar una sesión existente, vinculada y ready en el dashboard OpenWA. Ingresar URL raíz (o terminada en /api), API Key y UUID completo de sesión, no nombre ni API Key. Seleccionar compañías y responsables. Guardar.
6. Pulsar Probar conexión OpenWA. Confirmar que el número coincide. Configurar el webhook con el botón o manualmente en el dashboard: URL exacta mostrada, mismo secreto de firma HMAC y eventos message.received, message.ack, message.failed, message.reaction, session.status, session.authenticated, session.disconnected. No duplicar el registro. Para deshabilitarlo, usar el botón de Odoo; no desvincula el teléfono ni detiene otros servicios.
7. Verificar que la URL HTTPS de Odoo llega a la base correcta (dbfilter en despliegues multi-base) y que Cloudflare/Traefik permiten el POST sin desafío de navegador. No desactivar la verificación HMAC. La clave de API debe permitir consultar sesiones, enviar, descargar medios, resolver contactos y gestionar el webhook si se utiliza la configuración automática.
8. Plantillas: seleccionar la cuenta OpenWA, configurar documento/modelo, variables y adjunto como en Odoo, y pulsar Habilitar plantilla OpenWA. Se usa internamente approved por compatibilidad con el compositor; no es aprobación de Meta.
9. Iniciar con un número de pruebas y comprobar ida/vuelta en Conversaciones. No activar automatizaciones masivas hasta validar todos los casos.

## Diseño
- Se agregan proveedor y configuración a whatsapp.account. Los registros actuales conservan Meta. Las validaciones SQL y ORM todavía exigen sus credenciales al proveedor Meta.
- La cola, estados, chatter, contactos, ACL, automatizaciones y preparación de plantillas son los del módulo nativo.
- _send_with_identifier enruta el envío por cuenta. El bridge post_load adapta cuatro métodos de la clase no ORM de Odoo que se instancian directamente desde modelos; no intercepta HTTP globalmente. Si la cuenta no tiene el campo de proveedor o es Meta, delega a la función original. Reiniciar workers después de instalar/desinstalar.
- Documentos de Odoo: referencias locales privadas con ACL; luego conversión a base64 o envío de URL remota cuando procede. Límite local 32 MiB; OpenWA/WhatsApp pueden aplicar otros límites.
- Webhook dedicado con firma HMAC sobre cuerpo original, UUID coincidente, cuenta activa, bloqueo transaccional por cuenta y UID namespaced por sesión. Reutiliza _process_messages y _process_statuses.
- Correcciones de estados atrasados evitan regresión de leído/entregado a enviado. Los recibos que llegan antes del commit generan respuesta reintentable; los mensajes enviados fuera de Odoo no tendrán registro y sus recibos expirarán en OpenWA.
- Idempotencia de envío deriva de base/sesión/mensaje y se mantiene en reintentos. Requiere soporte de Idempotency-Key en el gateway. En respuesta ambigua revisar el chat antes de reenviar.
- Los LID se resuelven mediante OpenWA; no se tratan sus dígitos como teléfono. Si el número real no está disponible se devuelve error reintentable.
- Para chat OpenWA ilimitado se renueva una ventana interna de 14 días en cada cálculo (compatible con temporizador JS nativo). Una pestaña abierta por más de 14 días requiere refrescar. Se puede desactivar esta opción por cuenta.
- Se evita cambio de proveedor o UUID con historial; crear una nueva cuenta.
- En neutralización de Odoo, data/neutralize.sql desactiva cuentas OpenWA y borra claves. También se comprueba database.is_neutralized. Para clones manuales sin neutralización, desactivar OpenWA antes de arrancar la copia.
- Icono original en static/description/icon.png, visible en Apps. No se crea una aplicación de conversaciones separada.

## Alcance y límites
OpenWA no es Meta Cloud API: puede sufrir desconexiones, cambios de protocolo o restricciones. Los botones/listas de templates interactivos OpenWA se representan en texto y enlaces; no prometen botones nativos. La creación y vinculación QR de nuevas sesiones se realiza en OpenWA, no en Odoo. No se importan históricos ni se reflejan mensajes enviados manualmente desde el teléfono; los envíos originados en Odoo se registran de forma nativa. No se implementan grupos, newsletters, estados, encuestas, ni tarjetas de contacto nativas. Reacciones, adjuntos, ubicación entrante y respuesta citada dependen de los eventos de la versión instalada. Límite de recepción webhook 2 MiB; medios mayores se descargan por la ruta del proveedor. Si el webhook tiene tiempo límite corto, ampliar el timeout en el gateway conforme a la versión disponible. No se replica aprobación ni calidad Meta.

## Comprobaciones
Ejecutadas sin Odoo ni servidor OpenWA: compilación Python, XML válido, XPath de vistas encontrados en archivos suministrados y 9 tests unitarios aislados del adaptador (python checks/test_adapter.py). No se ha instalado en Odoo real ni probado el envío real. Validar actualización de la restricción SQL de credenciales, carga post_load en workers, vistas y ACLs en el runtime de destino.
Pruebas en staging antes de producción:
- Crear cuenta Meta existente y nueva OpenWA; probar Meta sin regresión.
- Comprobar cuenta OpenWA válida, incorrecta, desconectada y webhook con clave errónea.
- Enviar texto, PDF generado, JPG, audio y video; confirmar ID y estados.
- Recibir texto y multimedia, repetir webhook, probar 2 números y dos empresas.
- Plantilla con variables nombradas/posicionales, botones URL y reporte; envío automático.
- Probar reintento tras error, recibo temprano, LID y duplicados.
- Probar chat fuera de 24 horas, bloqueo y desbloqueo, recepción de reacción, respuesta citada.
- Confirmar que una copia neutralizada no envía.
- Verificar que n8n/SAT no contesten también al mismo número automáticamente.

## Referencias del contrato OpenWA
- https://docs.open-wa.org/guides/sending-messages
- https://docs.open-wa.org/guides/webhooks
- https://docs.open-wa.org/guides/authentication
- https://docs.open-wa.org/api-reference/webhook-controller-create
- https://docs.open-wa.org/integrations/n8n-node-reference

La documentación consultada corresponde a versiones actuales del gateway. La versión efectiva del VPS debe confirmarse y puede requerir ajustes, especialmente webhooks, media, LID e idempotencia.

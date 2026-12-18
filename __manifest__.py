{
    'name': 'WhatsApp - OpenWA',
    'summary': 'Proveedor OpenWA para WhatsApp Enterprise, junto a Meta',
    'version': '1.0.0',
    'category': 'Productivity/WhatsApp',
    'author': 'Copier Company S.A.C.',
    'license': 'LGPL-3',
    'depends': ['whatsapp'],
    'external_dependencies': {'python': ['requests']},
    'data': [
        'views/whatsapp_account_views.xml',
        'views/whatsapp_template_views.xml',
        'data/ir_cron.xml',
    ],
    'post_load': 'post_load',
    'installable': True,
    'application': True,
}

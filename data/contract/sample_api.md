name: Платёжный API «Учебный»
base_url: https://pay.example.test/v1
provider:
environments: test, prod
contract_env:

# Auth
scheme: api_key
in: заголовок X-Api-Key
required: no

scheme: oauth2
in: заголовок Authorization Bearer
required: no

scheme: mtls
in: клиентский сертификат TLS
required: no

# Method
http: POST
path: /payments
purpose: Создать платёж по заказу
fields: amount, orderId
money: amount
errors:
pagination: no

# Method
http: GET
path: /payments/{id}
purpose: Статус одного платежа
fields: id
money:
errors: 404
pagination: no

# Method
http: GET
path: /payments
purpose: Список платежей за период
fields: from, to
money:
errors:
pagination: no

# Method
http: POST
path: /refunds
purpose: Возврат по платежу
fields: paymentId, amount
money: amount
errors:
pagination: no

# Method
http: GET
path: /balance
purpose: Текущий баланс счёта
fields:
money:
errors: 401
pagination: no

# Method
http: POST
path: /payouts
purpose: Выплата на счёт получателя
fields: amount, account
money: amount
errors: 400, 409
pagination: no

# Method
http: POST
path: /webhooks
purpose: Зарегистрировать адрес уведомлений
fields: url, event
money:
errors:
pagination: no

# Method
http: DELETE
path: /webhooks/{id}
purpose: Снять регистрацию уведомления
fields: id
money:
errors: 404
pagination: no

# Method
http: GET
path: /reports/daily
purpose: Суммы за календарный день
fields: date
money:
errors:
pagination: no

# Method
http: POST
path: /auth/token
purpose: Выдать токен доступа
fields: clientId, clientSecret
money:
errors: 401
pagination: no

# Правовая позиция проекта

## Что делает проект

`sboom_ha` — Home Assistant integration для **локального** media-control устройств класса SberBoom. Взаимодействие с устройством происходит через **нативный сетевой протокол** на TLS-WebSocket поверх порта :20000, который само устройство публично анонсирует через mDNS в локальной сети.

Авторизация клиента — однократным **физическим нажатием кнопки** на корпусе устройства. Pair-handshake аналогичен тому, как любое другое приложение (включая официальное) подключается к колонке в локальной сети.

## Методология восстановления протокола

Знания о структуре протокола получены через **black-box behavioral observation** — наблюдение реакций собственного устройства в собственной локальной сети на сетевые запросы со стандартного клиента.

### Что использовалось

- Публичные RFC: TLS (8446), WebSocket (6455), mDNS/Zeroconf (6762, 6763), JSON (8259)
- Публично документированный proto-wire encoding ([protobuf.dev](https://protobuf.dev/programming-guides/encoding/))
- Стандартные сетевые утилиты: `nmap`, `avahi-browse`, Python `websockets` library

### Что НЕ использовалось

- Декомпиляция приложения / firmware
- Дизассемблирование binary
- Извлечение `.proto`-схем из mobile app или прошивки
- Обход технических средств защиты (TLS-bypass, signature, DRM)
- Cracking паролей или brute-force credentials
- Перехват чужого трафика (MITM на чужие соединения)
- Cloud-API / Sber-аккаунт / любые удалённые сервисы вендора
- Несанкционированный доступ — pair-handshake требует физического действия пользователя на корпусе устройства

См. `research/PROTOCOL.md` — полный journal эксперимента с воспроизводимыми скриптами.

## Правовые основания

### Ст. 1280 ГК РФ (императивная норма)

> «Лицо, правомерно владеющее экземпляром программы для ЭВМ или базы данных (пользователь), вправе без разрешения автора или иного правообладателя и без выплаты дополнительного вознаграждения... изучать, исследовать или испытывать функционирование такой программы в целях определения идей и принципов, лежащих в основе любого элемента программы для ЭВМ»

Также прямо разрешена **адаптация** программ для совместимости с другими программами и устройствами.

Норма императивна — не может быть ограничена лицензионным договором. Подтверждено судебной практикой и юридической экспертизой:
- [zakon.ru — Реверс-инжиниринг ПО и российское право](https://zakon.ru/blog/2016/10/11/reversinzhiniring_i_rossijskoe_pravo)
- [blog.lch.legal — Реверс-инжиниринг: правовое регулирование](https://blog.lch.legal/tproduct/388828150-789941865161-revers-inzhiniring-pravovoe-regulirovani)
- [Хакер — Право на реверс](https://xakep.ru/2016/09/02/reverse-rights/)

Правомерное владение в нашем случае — устройство приобретено в розничной торговле, документация подтверждает право собственности.

### EU Software Directive 2009/24/EC, ст. 6

В юрисдикциях EU black-box reverse engineering для **interoperability** прямо разрешён директивой о правовой охране ПО.

### EFF Coders' Rights — Reverse Engineering FAQ

Электронный фронтир документирует устоявшуюся практику: behavioral observation сетевого протокола собственного устройства не нарушает CFAA/DMCA при отсутствии circumvention технических средств защиты.

[EFF Coders' Rights Project Reverse Engineering FAQ](https://www.eff.org/issues/coders/reverse-engineering-faq)

## Анализ официальных документов SberDevices

### Правила гарантийного обслуживания

Источник: [sberdevices.ru/legal/warranty_rules](https://sberdevices.ru/legal/warranty_rules)

**п. 1.6**: «Компания **не предоставляет гарантии на совместимость** приобретаемого Устройства и устройств/программных продуктов, имеющихся у Потребителя, либо приобретённых им у третьих лиц. Компания **не несёт ответственности** за повреждения, причинённые устройствам и программному обеспечению третьих лиц при их совместном использовании с Устройством.»

**п. 6.1.г–д** упоминают «программное обеспечение сторонних разработчиков» и «несовместимость с оборудованием стороннего производства» как основания для отказа в **гарантийном** обслуживании, но не как запрет использования.

Документ **explicit допускает** использование устройства совместно с продуктами третьих лиц, оговаривая только границы гарантийных обязательств. Запретов на реверс-инжиниринг, изучение протоколов, или альтернативные клиенты — **отсутствуют**.

### Условия продаж

Источник: [sberdevices.ru/legal/sale_terms](https://sberdevices.ru/legal/sale_terms)

Содержит исключительно торговые условия (оферта, оплата, доставка, возврат). Положения о реверс-инжиниринге, API, протоколах или ограничениях использования **отсутствуют**.

### Условия использования виртуального ассистента «Салют»

Источник: [salute.sber.ru/salute_terms](https://salute.sber.ru/salute_terms/)

**п. 4.15**: «Пользователю запрещено осуществлять (и/или предпринимать попытки) копирование, воспроизведение, переработку, распространение... использование объектного/исходного программного кода» + «пытаться осуществить имитацию работы функций Виртуального ассистента».

Соглашение распространяется на **виртуального ассистента «Салют»** — голосовой/NLP-сервис (распознавание речи, ответы на вопросы, voice-навыки). Проект `sboom_ha` не использует виртуального ассистента и не имитирует его функции — реализует исключительно стандартные функции media-плеера (play, pause, next/previous, volume, seek, shuffle, repeat), являющиеся базовой функциональностью устройства, а не функцией ассистента. Виртуальный ассистент пользователя продолжает работать через собственный канал устройства, проект его не задействует.

## Позиция

Проект `sboom_ha`:

- Восстанавливает структуру нативного LAN-протокола устройства методом black-box behavioral observation, не задействуя декомпиляцию, дизассемблирование, обход технических средств защиты или несанкционированный доступ.
- Использует исключительно публичные стандарты сетевого взаимодействия (TLS, WebSocket, mDNS, JSON, proto-wire encoding) и эмпирически наблюдаемые reactions устройства на стандартные сетевые запросы.
- Реализует interoperability между устройством пользователя и системой Home Assistant — то есть ту самую цель, которая прямо предусмотрена ст. 1280 ГК РФ.
- Не затрагивает виртуального ассистента «Салют» и его cloud-сервисы — реализует только базовые функции media-плеера на уровне нативного LAN-протокола устройства.
- Не нарушает положений Правил гарантийного обслуживания SberDevices, которые прямо допускают использование устройства совместно с продуктами третьих лиц.

Проект распространяется AS-IS, без гарантий, не аффилирован с ПАО Сбербанк, SberDevices или их дочерними структурами. Право собственности на товарные знаки SberBoom, SberDevices, Салют принадлежит правообладателям; их упоминание в документации проекта является **nominative use** для обозначения совместимости.

## Источники

- [Гражданский кодекс РФ, ст. 1280](http://www.consultant.ru/document/cons_doc_LAW_64629/8c9a9f3d8867fa53d5a93e3ab07a39e26b1a51a8/)
- [SberDevices: Правила гарантийного обслуживания](https://sberdevices.ru/legal/warranty_rules)
- [SberDevices: Условия продаж](https://sberdevices.ru/legal/sale_terms)
- [Salute Terms — Условия использования виртуального ассистента](https://salute.sber.ru/salute_terms/)
- [Реверс-инжиниринг ПО и российское право — zakon.ru](https://zakon.ru/blog/2016/10/11/reversinzhiniring_i_rossijskoe_pravo)
- [Реверс-инжиниринг: правовое регулирование — blog.lch.legal](https://blog.lch.legal/tproduct/388828150-789941865161-revers-inzhiniring-pravovoe-regulirovani)
- [Право на реверс — xakep.ru](https://xakep.ru/2016/09/02/reverse-rights/)
- [EFF Coders' Rights Project Reverse Engineering FAQ](https://www.eff.org/issues/coders/reverse-engineering-faq)
- [EU Directive 2009/24/EC on the legal protection of computer programs](https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX%3A32009L0024)

## Личный профиль Zvuk

Подключение личного профиля добровольное. Интеграция обращается к сервису от имени пользователя. Для сохранения файла в медиатеку администратор задаёт разрешённый источник оригинала.

Для сверки GraphQL-операций использован проект [Zvuk Music API](https://github.com/trudenboy/zvuk-music) версии 0.6.6. Клиент SBoom работает без установки этой библиотеки.

```text
MIT License

Copyright (c) 2025 Zvuk Music API

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

```

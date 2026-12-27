from __future__ import annotations

from datetime import datetime, timedelta

BANK = "Banco de Prueba <avisos@pichincha.com>"
FOOTER = ("Si no reconoces esta transacción llama al 043000000. Nunca compartas tu clave ni códigos de seguridad con "
          "nadie, ante dudas llama: 3000000")


class Mailbox:
    def __init__(self, now: datetime):
        self.now = now
        self.mails: list[dict] = []

    def add(self, at: datetime, subject: str, *rows: str, sender: str = BANK) -> str:
        mail_id = f"mail{len(self.mails):04d}"
        body = "".join(f'<tr class="f"><td style="padding:4px">{r}</td></tr>' for r in (*rows, FOOTER))
        self.mails.append({"id": mail_id, "at": int(at.timestamp() * 1000), "from": sender, "subject": subject,
                           "body": f"<html><head><style>td{{margin:0}}</style></head><body><table>{body}</table></body></html>"})
        return mail_id

    def card(self, at: datetime, shop: str, amount: float) -> str:
        return self.add(at, "Aviso de consumo", "Estimado cliente:", "Se realizó un consumo con tu tarjeta de débito.",
                        f"Establecimiento: {shop}", f"Valor: USD {amount:.2f}", f"Fecha: {at:%d/%m/%Y %H:%M}")

    def cash(self, at: datetime, amount: float) -> str:
        return self.add(at, "Aviso de retiro", f"Se realizó un retiro de efectivo por USD {amount:.2f} en el cajero CENTRO "
                                               f"el {at:%d/%m/%Y} a las {at:%H:%M}.")

    def other_layouts(self, at: datetime) -> None:
        when = ("Fecha", f"{at:%Y-%m-%d %H:%M:%S}")
        self.add(at, "Compra con tarjeta por 11.50 USD", "Gracias por usar tu tarjeta en STEAM GAMES.", "$11.50", "•••• 1234",
                 "Lugar", "840-5550100, UNITED STATES", *when)
        self.add(at, "Transferencia a otros bancos enviada exitosa", "Tu transferencia por 20.00 ha sido acreditada "
                 "exitosamente a la cuenta de BANCO DE PRUEBA.", "$20.00", "Institución Destino", "BANCO DE PRUEBA")
        self.add(at, "Pago de COMPRA PAQUETE MOVISTAR COMPRA PAQUETE por 5.35 USD", "Pago de servicios", "$5.00",
                 "Cuenta del débito", "••••1234", "Cargo servicio financiero", "$0.35", "Valor total", "$5.35", *when)
        self.add(at, "Cada $20 de consumo te acerca a ganar $5,000", "Regístrate y participa con tus compras.")

    def sent(self, at: datetime, receiver: str, amount: float, concept: str) -> str:
        return self.add(at, "Transferencia enviada", f"Realizaste una transferencia a favor de {receiver} por USD "
                                                     f"{amount:.2f}. Concepto: {concept}")

    def income(self, at: datetime, sender: str, amount: float, concept: str) -> str:
        return self.add(at, "Transferencia recibida", "Has recibido una transferencia en tu cuenta.",
                        f"Ordenante: {sender}", f"Monto: $ {amount:.2f}".replace(".", ","), f"Concepto: {concept}",
                        f"Fecha y hora: {at:%d/%m/%Y %H:%M}")


def three_months(now: datetime) -> Mailbox:
    box, start = Mailbox(now), (now - timedelta(days=95)).replace(hour=12, minute=0, second=0, microsecond=0)
    shops = [("KFC URDESA", 6.5), ("UBER *TRIP", 4.1), ("MI COMISARIATO CENTRO", 18.75), ("SWEET AND COFFEE", 3.8),
             ("PAPELERIA CENTRAL", 2.6), ("PEDIDOSYA", 9.4), ("FYBECA CENTRO", 7.2)]
    for day in range(95):
        at = start + timedelta(days=day)
        if (at + timedelta(days=1)).day == 1 or at.day == 15:
            box.income(at.replace(hour=9), "EMPRESA DE PRUEBA S.A.", 400, "ROL DE PAGOS")
        if at.day == 3:
            box.card(at.replace(hour=7), "NETFLIX.COM", 9.19)
        if at.day == 20:
            box.add(at.replace(hour=8), "Débito automático", "Se realizó un débito automático por USD 15.68 por concepto de "
                                                             "CLARO POSTPAGO")
        if day % 8 == 1:
            box.cash(at.replace(hour=16), 40)
        if day % 2 == 0:
            shop, amount = shops[(day // 2) % len(shops)]
            box.card(at.replace(hour=13, minute=day % 60), shop, amount + (day % 5) / 10)
    dinner = now - timedelta(days=4)
    box.card(dinner, "PIZZERIA DE PRUEBA", 30)
    box.income(dinner + timedelta(days=1), "PEREZ SOLIS ANA LUCIA", 10, "pizza")
    return box

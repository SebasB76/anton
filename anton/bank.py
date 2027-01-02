from __future__ import annotations

import html
import re
import unicodedata
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .store import plain

READER = 4

CATEGORIES = {
    "Supermercado": "supermaxi megamaxi comisariato supermercado mercado despensa viveres fruta huevos tia tuti aki "
                    "coral gran_aki santa_maria hipermarket minimarket",
    "Comida fuera": "restaurante restaurant comida almuerzo cena desayuno pizza pizzeria hamburguesa burger encebollado "
                    "ceviche cebiche sushi chifa salchipapa bolon pollo menestras parrilla asados marisqueria comedor "
                    "wings tacos shawarma picanteria food empanada hot_dog patio_de_comidas",
    "Café y snacks": "cafe cafeteria coffee helado heladeria panaderia pasteleria dulceria snack galleta chocolate "
                     "tienda bakery jugos",
    "Transporte": "taxi bus metrovia aerovia pasaje pasajes gasolina gasolinera estacion_de_servicio peaje parqueo "
                  "parqueadero parking carrera cabify terminal_terrestre combustible",
    "Universidad": "universidad papeleria copias copiadora libreria libro libros impresion calculadora cuaderno "
                   "matricula colegiatura curso udemy coursera platzi",
    "Suscripciones": "suscripcion membresia subscription prime_video",
    "Salud": "farmacia farmacias medico medica clinica hospital laboratorio dentista odontologia doctor pastillas optica "
             "consultorio gimnasio gym",
    "Ocio": "cine cines cancha futbol fiesta cerveza licoreria licores bar concierto discoteca karaoke entradas ticketshow "
            "salida billar bowling",
    "Compras": "ropa zapatos zapateria calzado boutique peluqueria barberia corte regalo audifonos camiseta mouse teclado "
               "bazar almacen almacenes ferreteria mall tecnologia computadora perfumeria",
    "Casa": "luz agua arriendo alquiler alicuota gas energia electrica condominio muebles lavanderia",
    "Celular e internet": "recarga recargas celular internet telefonia plan_celular plan_postpago postpago prepago",
    "Transferencias": "",
    "Otros": "",
}

BRANDS = {
    "de una banco pichincha": ("Deuna", "Transferencias"),
    "uber eats": ("Uber Eats", "Comida fuera"), "ub eats": ("Uber Eats", "Comida fuera"), "uber": ("Uber", "Transporte"),
    "didi": ("DiDi", "Transporte"), "indrive": ("inDrive", "Transporte"), "indriver": ("inDrive", "Transporte"),
    "primax": ("Primax", "Transporte"), "terpel": ("Terpel", "Transporte"), "atimasa": ("Atimasa", "Transporte"),
    "pedidosya": ("PedidosYa", "Comida fuera"), "pedidos ya": ("PedidosYa", "Comida fuera"),
    "rappi": ("Rappi", "Comida fuera"), "kfc": ("KFC", "Comida fuera"), "mcdonald": ("McDonald's", "Comida fuera"),
    "burger king": ("Burger King", "Comida fuera"), "tropiburger": ("Tropi Burger", "Comida fuera"),
    "menestras del negro": ("Menestras del Negro", "Comida fuera"), "pizza hut": ("Pizza Hut", "Comida fuera"),
    "domino": ("Domino's", "Comida fuera"), "carls jr": ("Carl's Jr.", "Comida fuera"),
    "sweet and coffee": ("Sweet & Coffee", "Café y snacks"), "sweet coffee": ("Sweet & Coffee", "Café y snacks"),
    "juan valdez": ("Juan Valdez", "Café y snacks"), "starbucks": ("Starbucks", "Café y snacks"),
    "netflix": ("Netflix", "Suscripciones"), "spotify": ("Spotify", "Suscripciones"),
    "disney": ("Disney+", "Suscripciones"), "hbo": ("HBO Max", "Suscripciones"), "youtube": ("YouTube", "Suscripciones"),
    "google one": ("Google One", "Suscripciones"), "google storage": ("Google One", "Suscripciones"),
    "apple com bill": ("Apple", "Suscripciones"), "icloud": ("iCloud", "Suscripciones"),
    "openai": ("ChatGPT", "Suscripciones"), "chatgpt": ("ChatGPT", "Suscripciones"),
    "anthropic": ("Claude", "Suscripciones"), "claude ai": ("Claude", "Suscripciones"),
    "amazon prime": ("Amazon Prime", "Suscripciones"), "github": ("GitHub", "Suscripciones"),
    "steam": ("Steam", "Ocio"), "playstation": ("PlayStation", "Ocio"), "xbox": ("Xbox", "Ocio"),
    "supercines": ("Supercines", "Ocio"), "cinemark": ("Cinemark", "Ocio"),
    "amazon": ("Amazon", "Compras"), "aliexpress": ("AliExpress", "Compras"), "temu": ("Temu", "Compras"),
    "shein": ("Shein", "Compras"), "de prati": ("De Prati", "Compras"), "etafashion": ("Etafashion", "Compras"),
    "rm": ("RM", "Compras"), "mr books": ("Mr. Books", "Compras"),
    "supermaxi": ("Supermaxi", "Supermercado"), "megamaxi": ("Megamaxi", "Supermercado"),
    "mi comisariato": ("Mi Comisariato", "Supermercado"), "tia": ("Tía", "Supermercado"),
    "tuti": ("Tuti", "Supermercado"), "gran aki": ("Gran Akí", "Supermercado"), "aki": ("Akí", "Supermercado"),
    "fybeca": ("Fybeca", "Salud"), "sana sana": ("Sana Sana", "Salud"), "sanasana": ("Sana Sana", "Salud"),
    "cruz azul": ("Cruz Azul", "Salud"), "pharmacys": ("Pharmacy's", "Salud"),
    "claro": ("Claro", "Celular e internet"), "conecel": ("Claro", "Celular e internet"),
    "movistar": ("Movistar", "Celular e internet"), "otecel": ("Movistar", "Celular e internet"),
    "tuenti": ("Tuenti", "Celular e internet"), "cnt": ("CNT", "Celular e internet"),
    "netlife": ("Netlife", "Celular e internet"), "megadatos": ("Netlife", "Celular e internet"),
    "cnel": ("CNEL", "Casa"), "interagua": ("Interagua", "Casa"), "espol": ("ESPOL", "Universidad"),
}

LABELS = {
    "amount": "valor|monto|importe|total|valor total|monto total|valor de la transaccion|monto de la transaccion|"
              "valor transaccion|monto transaccion|valor del consumo|valor consumo|monto del consumo|valor debitado|"
              "valor acreditado|monto debitado|monto acreditado|valor transferido|monto transferido|valor retirado|"
              "monto retirado|valor pagado|valor de la transferencia|monto de la transferencia|valor de la compra",
    "balance": "saldo|saldo disponible|saldo actual|nuevo saldo|saldo contable|saldo en cuenta|saldo de la cuenta",
    "fee": "comision|costo|tarifa|costo del servicio|costo de la transaccion|iva|impuesto|comision iva|cupo|"
           "cupo disponible|cupo utilizado|cargo|cargo por servicio|cargo servicio financiero",
    "date": "fecha|fecha y hora|fecha hora|fecha de transaccion|fecha de la transaccion|fecha transaccion|"
            "fecha del consumo|fecha de consumo|fecha consumo|fecha de la transferencia|fecha y hora de la transaccion",
    "clock": "hora|hora de la transaccion|hora transaccion",
    "merchant": "establecimiento|comercio|nombre del comercio|nombre comercio|nombre del establecimiento|"
                "nombre establecimiento|local",
    "spot": "lugar|lugar de consumo|lugar del consumo|lugar de la transaccion",
    "receiver": "beneficiario|nombre del beneficiario|nombre beneficiario|destinatario|nombre del destinatario|contacto|"
                "nombre|nombres|nombre del titular destino|a favor de|transferido a|enviado a|titular cuenta destino",
    "sender": "ordenante|nombre del ordenante|nombre ordenante|enviada por|enviado por|remitente|nombre del remitente|"
              "transferido por|recibido de|depositante|nombre del depositante|emisor",
    "service": "servicio|empresa|convenio|institucion|proveedor|razon social|nombre de la empresa|tipo de servicio",
    "place": "cajero|cajero automatico|ubicacion|agencia|ubicacion del cajero",
    "type": "transaccion|tipo de transaccion|tipo transaccion|tipo|operacion|tipo de operacion|movimiento|"
            "tipo de movimiento",
    "concept": "concepto|descripcion|motivo|detalle|observacion|observaciones|comentario|glosa",
    "ref": "referencia|numero de referencia|no de referencia|documento|numero de documento|no documento|comprobante|"
           "numero de comprobante|autorizacion|numero de autorizacion|codigo de autorizacion|numero de transaccion|"
           "codigo de transaccion|secuencial|numero de operacion|n de documento",
    "account": "cuenta|numero de cuenta|cuenta origen|cuenta de origen|cuenta destino|cuenta de destino|cuenta debito|"
               "cuenta del debito|cuenta ordenante|cuenta debitada|cuenta acreditada|cuenta beneficiario|"
               "tarjeta|numero de tarjeta|tarjeta usada|"
               "tarjeta terminada en|tarjeta no|cuenta no|cedula|identificacion|cuenta de ahorros|cuenta corriente",
    "bank": "institucion destino|banco destino",
    "other": "canal|banco|banco origen|banco beneficiario|estado|ciudad|pais|moneda|correo|telefono|"
             "nombre del banco|institucion financiera|institucion origen|"
             "forma de pago|tipo de cuenta|cliente|titular",
}
LABEL_KIND = {name: kind for kind, names in LABELS.items() for name in names.split("|")}
FILL_ORDER = ("amount", "balance", "fee", "date", "clock", "ref", "account", "merchant", "spot", "receiver", "sender",
              "service", "place", "bank", "type", "concept", "other")

MONEY = re.compile(r"(?:\busd|us\$|\$)\s*\$?\s*(\d[\d.,]*)|\b(\d[\d.,]*)\s*(?:usd|dolares)\b", re.I)
BARE_MONEY = re.compile(r"^(?:usd|us\$|\$)?\s*\$?\s*(\d[\d.,]*)\s*(?:usd|dolares)?\.?$", re.I)
ONE_TIME_CODE = re.compile(r"\b(?:codigo|clave|token|pin|otp)\b(?:(?:[^.,;]|\.\d){0,100}?\bes\b\s*:?|[^.,;:]{0,40}:)\s*"
                           r"\d{4,8}\b", re.I)
CODE_ON_ITS_OWN = re.compile(r"\b(?:codigo|clave|token|pin|otp)\b[^\n.]{0,40}\n\d(?:\s?\d){3,7}(?:\n|$)", re.I)
CODE_IN_SUBJECT = re.compile(r"\b(?:codigos?|claves?|token|otp|contrasena)\b", re.I)
NOT_A_SECRET = re.compile(r"codigo\s+(?:de\s+)?(?:autorizacion|transaccion|comercio|referencia|operacion|qr)", re.I)
FAILED = re.compile(r"(?:transacci?on|transferencia|consumo|compra|pago|retiro|operacion|debito)[^.\n]{0,60}?"
                    r"(?:no se (?:pudo|realizo|proceso|completo|efectuo)|rechazad|negad|declinad|fallid|no fue|sin exito|"
                    r"no exitos)|no se (?:pudo|realizo|proceso|completo) (?:la|el|tu|su)", re.I)
NOT_YET = re.compile(r"en proceso|pendiente de|se (?:debitara|cobrara|acreditara|realizara)|proximo (?:pago|debito|"
                     r"vencimiento)|\bvence\b|programad[oa] para", re.I)
NOT_A_MOVEMENT = re.compile(r"estado de cuenta|pago minimo|total a pagar|\bcupos?\b|\blimites?\b|oferta|promocion|"
                            r"\bgana[rs]?\b|premio|sorteo|preaprobad|pre aprobad|descuento|beneficios|encuesta|recargaste|"
                            r"oportunidad|\bparticipa|\btasas?\b|aprovecha|\bcada (?:\$|usd)|\brifas?\b|concurso|campanas?\b|beneficio\b|"
                            r"\bganaste\b|ganador|registrate|inscribete", re.I)
PROMOTION = re.compile(r"oportunidades|\bsorte(?:o|os|amos|ar\w*)\b|\bparticipa(?:r|s|n|ndo|cion)?\b|registrate|inscribete|"
                       r"aprovecha|\brifas?\b|\bconcursos?\b|\bpremios?\b|\bgan(?:a|ar|as|aste|e|es|en|ador\w*)\b|"
                       r"\bpromocion(?:es|al)?\b|\bcampanas?\b|\bbeneficios?\b|"
                       r"aplican (?:terminos|condiciones|restricciones)", re.I)
SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚÑ¡¿])")
HAPPENED = re.compile(r"\bse (?:ha )?(?:realizo|realizado|registro|registrado|efectuo|efectuado|proceso|procesado|debito|debitado|"
                      r"acredito|acreditado)\b|\b(?:realizaste|pagaste|compraste|recibiste|transferiste|retiraste|enviaste)\b|"
                      r"\bhas (?:realizado|recibido|pagado)\b|gracias por usar|"
                      r"^(?:compra|consumo|pago|transferencia|retiro)\b.{0,60} por (?:usd |us\$|\$)? ?\d", re.I)
FOOTER = re.compile(r"^(?:si (?:no|usted|tu|tienes|tiene|desconoce)|nunca|jamas|recuerda|recuerde|importante|por seguridad|"
                    r"por tu seguridad|comunicate|comuniquese|llama|para mayor|ante cualquier|no compart|este (?:correo|"
                    r"mensaje|e ?mail)|has recibido est|la informacion contenida|consejos|protege|evita|visita|descarga)",
                    re.I)
KINDS = [(kind, re.compile(rule, re.I)) for kind, rule in (
    ("refund", r"\b(?:reverso|reversion|reversad[oa]|anulacion|anulad[oa]|devolucion|extorno)\b"),
    ("own", r"entre (?:tus|sus|mis) cuentas|cuentas? propias?"),
    ("saving", r"ahorro programado|meta de ahorro|\btu meta\b|deposito a plazo|\bpoliza\b|\binversion\b"),
    ("card", r"pago (?:de |a |realizado a )?(?:la |su |tu )?tarjeta|pago de (?:consumos|estado de cuenta)"),
    ("cash", r"\bretir(?:o|aste|ado)\b|avance (?:de|en) efectivo"),
    ("in", r"recibiste|has recibido|acabas de recibir|\brecibid[oa]s?\b|transferencia a (?:tu|su) cuenta|"
           r"deposito (?:a|en|recibido|de)\b|te (?:ha )?(?:transfirio|transferido|envio|enviado)|"
           r"acredit(?:acion|amos|aron|ado|ada|o)\b(?!.*cuenta (?:del? )?(?:beneficiari|destin))|"
           r"abono (?:a|en) (?:tu|su) cuenta|nota de credito"),
    ("service", r"debito automatico|debito por convenio|pago de (?:tu |su )?(?:servicios?|planilla)|recaudacion|"
                r"^pago de (?!(?:la |tu |su )?(?:tarjeta|consumo)|(?:tu |su |una )?compra (?:en|con|por)\b).{3,80}? por "
                r"(?:usd |us\$|\$)? ?\d"),
    ("purchase", r"\bconsumos?\b|\bcompras?\b|\bcompraste\b|\bpagaste\b|pago con|transaccion con (?:tu|su) tarjeta|"
                 r"pago en (?:el )?(?:establecimiento|comercio|linea)|codigo qr"),
    ("out", r"transferencia (?:a (?:otros? bancos?|terceros) )?(?:enviada|realizada|exitosa|"
            r"ingresada|directa|interbancaria|efectuada)|transferiste|"
            r"enviaste|(?:realizad[oa]|realizaste|realizo|efectu\w+|hiciste|ejecut\w+) (?:con exito )?(?:una |la |tu |su )?"
            r"transferencia|transferencia (?:se |fue |ha sido )?(?:realiz|efectu|proces)|recibio tus"),
    ("transfer", r"\btransferencia\b"),
    ("debit", r"nota de debito|\bdebitos?\b|\bdebitad[oa]\b|\bdebitamos\b"),
    ("payment", r"\bpagos?\b"))]
VAGUE = ("transfer", "debit", "payment")
MOVEMENT = re.compile(r"consumo|compra|transferencia|retiro|debito|deposito|acredit|\bpago\b|reverso", re.I)
SALARY = re.compile(r"nomina|sueldo|salario|rol de pago|remuneracion|quincena|honorarios|\bbeca\b", re.I)
COMPANY = re.compile(r"\b(?:cia|ltda|s ?a|s ?a ?s|c ?a|corp|corporacion|compania|empresa|universidad|escuela|colegio|"
                     r"comercial|distribuidora|importadora|cooperativa|banco|fundacion|asociacion|ministerio|municipio|"
                     r"seguros|servicios|industrias|grupo|instituto|iess|sri|store|shop|tienda|restaurante)\b")
CITIES = re.compile(r"\s+(?:guayaquil|quito|duran|samborondon|daule|cuenca|gye|uio|cue|ambato|manta|machala|salinas|"
                    r"playas|ecuador|amsterdam|dublin|luxembourg|san francisco)$")
COUNTRY = re.compile(r"\s+(?:ec|ecu|us|usa|nld|irl|lux|gbr|esp|col|per|chl|swe)$")
PROCESSOR = re.compile(r"^(?:dlc|dl|paypal|pp|py|sp|mp|sq|izi|pmt|ebn|dlocal|google|pay)\s*\*\s*", re.I)
CLIP = re.compile(r"\s+(?:por|el dia|el \d+|con|realizad\w*|a las|mediante|fecha|usando|desde|valor|monto|usd|tarjeta|ha|"
                  r"te|hacia|en la cuenta|a (?:tu|su) cuenta|en (?:tu|su))\b|\s*[$;(,:]|\s+us\$|\.(?:\s|$)", re.I)
NOT_A_NAME = re.compile(r"^(?:tu|su|sus|tus|otr[oa]s?|la|las|los|el|un|una|cuenta|traves|nombre|partir|favor|linea|nuestr\w+|"
                        r"est[ea]|"
                        r"credito|debito|efectivo|dinero|forma|acuerdo|fecha|valor|tarjeta|ahorros?|corriente|usd|us|"
                        r"cajero|exito|proceso|manera|parte|banco|caso|transferencia|consumo|compra|pago|retiro|servicios?|"
                        r"exterior|\d.*)\b", re.I)
NUMBERED_SHOP = re.compile(r"\d{1,4} (?!USD\b|DOLARES\b|CUOTAS\b|DE\b)[A-ZÑ]{3,}")
SMALL_WORDS = {"de", "del", "la", "las", "los", "y", "el", "en", "e"}
ACRONYMS = {"kfc", "espol", "cnt", "cnel", "cc", "sa", "iess", "sri", "utpl", "ups", "ucsg", "uees", "ug", "tv", "sas"}
MONTHS = {name: number for number, name in enumerate(
    ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"), 1)} | {
    "jan": 1, "apr": 4, "aug": 8, "set": 9, "dec": 12}
DATE = re.compile(r"\b(\d{1,4})[/.\-](\d{1,2}|[a-z]{3,10})[/.\-](\d{2,4})\b|"
                  r"\b(\d{1,2})(?:\s+de)?\s+([a-z]{3,10})\.?(?:\s+del?)?,?\s+(\d{4})\b", re.I)
CLOCK = re.compile(r"\b(\d{1,2}):(\d{2})(?::\d{2})?(?:\s*([ap])\.?\s*m\b)?", re.I)
GIVEN_NAMES = set(
    "adrian adriana agustin alberto alejandra alejandro alexander alexandra alex alfredo alicia alisson allison ana andrea "
    "andres angel angela anthony antonio ariana ariel arturo ashley bryan camila carla carlos carmen carolina catalina "
    "cecilia cesar christian cristian cristina cristhian dayana daniel daniela dario david denisse diana diego domenica "
    "doris edison eduardo elena elizabeth emilia emilio emily enrique erick erika ernesto esteban estefania eva fabian "
    "fabricio felipe fernanda fernando francisco franklin gabriel gabriela genesis gustavo gonzalo guillermo hector "
    "henry hugo ignacio ines isaac isabel isabella ivan ivonne jacqueline jaime javier jennifer jessica jimmy joaquin joel "
    "john johanna jonathan jorge jose josue joselyn juan juana julia julian juliana julio karen karina karla katherine "
    "kevin kerly laura leonardo leonela leticia lissette lorena lourdes lucas lucia luis luisa maite manuel marcela marcelo "
    "marco marcos margarita maria mariana mario marlon marta martha martin mateo matias mauricio melanie melissa mercedes "
    "michael michelle miguel milena mishell monica nancy naomi natalia nathaly nicolas nicole noelia odalys omar oscar "
    "pablo pamela paola patricia patricio paul paula paulina pedro rafael ramon raul rebeca ricardo roberto rocio rodrigo "
    "ronald rosa ruben samantha samuel sandra santiago sara saul sebastian sergio silvia sofia solange sonia stefany "
    "steven susana teresa tomas valentina valeria vanessa veronica vicente victor victoria viviana walter wendy wilson "
    "xavier ximena yadira yolanda zoila "
    "abel abigail alba alan amalia amelia ambar anabel anahi angelica angelo aracely armando ashly aurora barbara "
    "beatriz belen benjamin bernardo betty blanca brenda byron carlota cecibel celeste cinthya clara claudia cristobal "
    "cynthia damian danilo danny darwin debora delia derian dennis dolores edgar edwin efrain elias elisa elsa elvis "
    "emanuel emma enma ernestina esperanza estela ester eugenia evelyn ezequiel fanny fatima federico felix fernan "
    "freddy galo geovanny geovanna german gilda gina gladys gloria graciela gregorio grace guadalupe hernan hilda holger "
    "humberto irene iris irma israel italo ivette jairo janeth jean jefferson jenny jeremy joaquina johan johnny jonas "
    "josefa josefina jostin karol kathy katty kenia kimberly lady leidy lenin leonor lidia liliana lilian lisbeth "
    "lizbeth lola lorenzo luciana luciano luz magdalena maira manuela marcia margoth mariela marina marilyn maritza marisol "
    "mayra melany miriam mirian moises monserrate narcisa nataly nathalia nelly nelson nestor nieves nora norma octavio "
    "olga orlando pilar priscila ramiro rebecca regina renato rene rita robert robinson rodolfo rosalia roxana "
    "ruth salome segundo selena silvana simon sixto stalin stephany susy tania tatiana valentin vanesa vinicio virginia "
    "washington wellington william wladimir yajaira yuliana yuri zulema".split())
SAFE_WORDS = set(" ".join(LABEL_KIND).split()) | set(
    "a al con de del el en es esta este fue ha has hemos la las le les lo los no o para por que se si sin su sus te tu tus "
    "un una y ya usted estimado estimada cliente hola aviso avisos notificacion notificaciones informamos informa "
    "comunicamos comunica registrado registro registrar realizado realizada realizaste realizo efectuado efectuada consumo "
    "consumos compra compras transferencia transferencias transaccion transacciones retiro retiros deposito depositos "
    "debito debitos credito creditos pago pagos servicio servicios automatico automatica cajero cajeros tarjeta tarjetas "
    "cuenta cuentas ahorros ahorro corriente exitosa exitoso exito recibida recibido recibiste enviada enviado enviaste "
    "acreditacion acreditado acredito debitado debitada linea banca movil web internet app banco austro bankard "
    "bolivariano deuna diners club guayaquil internacional machala pacifico peigo pichincha produbanco visa mastercard "
    "american express usd dolares valor saldo disponible terminada fecha hora lunes martes miercoles "
    "jueves viernes sabado domingo enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre "
    "diciembre am pm gracias atentamente correo electronico mensaje seguridad clave codigo entidad ecuador reverso "
    "anulacion avance efectivo sucursal ventanilla corresponsal punto tu banco siguiente siguientes datos detalle "
    "informacion operacion exterior nacional nuevo nueva mediante traves desde hasta entre propia propias".split())


def fold(text: str) -> str:
    return "".join(unicodedata.normalize("NFD", c)[0] for c in text)


def lines_of(markup: str) -> list[str]:
    text = re.sub(r"(?is)<(style|script|title)\b.*?</\1>|<!--.*?-->", " ", markup)
    if re.search(r"(?i)</?(?:p|br|td|tr|div|table|html|body|span)\b", text):
        text = re.sub(r"\s+", " ", text)
        text = re.sub(r"(?i)<br\b[^>]*>|</(?:p|td|th|tr|div|li|h\d|table)>", "\n", text)
        text = re.sub(r"<[^>]*>", "", text)
    text = html.unescape(text)
    found = (" ".join(re.sub(r"[\u200b-\u200f\u034f\u00ad\ufeff*_]{2,}|[\u200b-\u200f\u034f\u00ad\ufeff]", "", line).split())
             for line in text.splitlines())
    return [line for line in found if re.search(r"\w", line)]


def digits_in(raw: str) -> str:
    found = re.search(r"\d[\d.,]*", raw)
    return found[0].rstrip(".,") if found else ""


def amounts_in(raw: str) -> tuple[float | None, float | None]:
    digits = digits_in(raw)
    if re.fullmatch(r"\d{1,3}\.\d{3}", digits) and float(digits) > 0:
        small, large = round(float(digits), 2), float(digits.replace(".", ""))
        return (small, None) if digits.startswith("0") else (small, large)
    return amount_in(digits), None


def amount_in(raw: str) -> float | None:
    digits = digits_in(raw)
    if not digits:
        return None
    cut = max(digits.rfind("."), digits.rfind(","))
    has_cents = cut >= 0 and len(digits) - cut - 1 <= 2
    whole = re.sub(r"[.,]", "", digits[:cut] if has_cents else digits) or "0"
    value = float(f"{whole}.{digits[cut + 1:]}" if has_cents else whole)
    return round(value, 2) if value > 0 else None


def _is_name(value: str) -> bool:
    return bool(re.search(r"[A-Za-zÀ-ÿ]{2,}", value)) and not BARE_MONEY.match(fold(value))


def _fits(kind: str, value: str) -> bool:
    flat = fold(value)
    if kind in ("amount", "balance", "fee"):
        return bool(BARE_MONEY.match(flat) or MONEY.search(flat))
    if kind == "date":
        return bool(DATE.search(flat))
    if kind == "clock":
        return bool(CLOCK.search(flat))
    if kind in ("ref", "account"):
        return bool(re.search(r"\d", value))
    if kind in ("merchant", "receiver", "sender", "service"):
        return _is_name(value) and not DATE.fullmatch(flat) and len(value) <= 80
    return not (MONEY.search(flat) and MOVEMENT.search(flat))


def _label(line: str) -> tuple[str, str] | None:
    before, colon, after = line.partition(":")
    if colon and (kind := LABEL_KIND.get(plain(before))) and not re.match(r"\d", after):
        return kind, after.strip()
    if kind := LABEL_KIND.get(plain(line)):
        return kind, ""
    if line.endswith(":") and len(line) <= 40:
        return "other", ""
    words = line.split()
    for size in range(min(4, len(words) - 1), 0, -1):
        kind, rest = LABEL_KIND.get(plain(" ".join(words[:size]))), " ".join(words[size:])
        if kind in ("amount", "balance", "fee") and BARE_MONEY.match(fold(rest)):
            return kind, rest
        if kind in ("merchant", "receiver", "sender") and words[0][0].isupper() and rest.isupper() and _is_name(rest):
            return kind, rest
    return None


def fields_of(lines: list[str]) -> tuple[dict[str, str], list[str]]:
    fields: dict[str, str] = {}
    prose: list[str] = []
    waiting: list[str] = []
    values: list[str] = []

    def settle() -> None:
        left = list(values)
        for kind in sorted(waiting, key=FILL_ORDER.index):
            hit = next((v for v in left if _fits(kind, v)), None)
            if hit is not None:
                left.remove(hit)
                fields.setdefault(kind, hit)
        prose.extend(left)
        waiting.clear()
        values.clear()

    for line in lines:
        found = _label(line)
        if found and (not found[1] or not _fits(found[0], found[1])):
            if values:
                settle()
            waiting.append(found[0])
        elif found:
            settle()
            fields.setdefault(*found)
        elif waiting and len(values) < max(3, len(waiting)):
            values.append(line)
        else:
            settle()
            prose.append(line)
    settle()
    return fields, prose


def moment_of(text: str, sent: datetime, tz: ZoneInfo) -> tuple[datetime, bool]:
    flat, local = fold(text), sent.astimezone(tz)
    for m in DATE.finditer(flat):
        a, b, c = (m[1], m[2], m[3]) if m[1] else (m[4], m[5], m[6])
        month = int(b) if b.isdigit() else MONTHS.get(b[:3].lower(), 0)
        year, day = (int(a), int(c)) if len(a) == 4 else (int(c) + (2000 if len(c) == 2 else 0), int(a))
        for d, mo in ((day, month), (month, day)):
            try:
                date = datetime(year, mo, d, 12, tzinfo=tz)
            except ValueError:
                continue
            if not timedelta(days=-2) <= local - date <= timedelta(days=6):
                continue
            clock = CLOCK.search(flat, m.end(), m.end() + 40) or CLOCK.search(flat)
            if clock and int(clock[1]) < 24 and int(clock[2]) < 60:
                hour = int(clock[1]) % 12 + (12 if clock[3].lower() == "p" else 0) if clock[3] else int(clock[1])
                at = date.replace(hour=hour, minute=int(clock[2]))
                if at <= local + timedelta(minutes=10):
                    return at, True
            return (local if date.date() == local.date() else date), False
    return local, False


def _prose_names(text: str, links: str) -> list[str]:
    flat, found = fold(text), []
    for m in re.finditer(rf"\b(?:{links})\s+", flat, re.I):
        rest = text[m.end():]
        cut = CLIP.search(" " + fold(rest))
        name = rest[:max(0, cut.start() - 1)] if cut else rest
        name = re.sub(r"(?i)^(?:(?:el|la)\s+)?(?:establecimiento|comercio|local|tienda|empresa|servicio|"
                      r"compra paquetes?|recarga|planilla(?: de)?|sr\.?a?|señora?)\s+", "", name.strip()).strip(" .\"«»'")
        if name and len(name) <= 60 and _is_name(name) and (NUMBERED_SHOP.match(name) or not NOT_A_NAME.match(fold(name))):
            found.append(name)
    return found


def _sender_in_prose(text: str) -> str:
    m = re.search(r"\bque\s+([^.,:;$\d]{3,60}?)\s+(?:te\s+)?(?:ha|acaba|realizo|transfirio|envio|hizo)\b", fold(text), re.I)
    if m and not NOT_A_NAME.match(m[1]):
        return text[m.start(1):m.end(1)]
    return next(iter(_prose_names(text, "de parte de|por parte de|de")), "")


def category_of(*texts: str) -> str:
    for text in texts:
        words = plain(text).split()
        joined = f" {' '.join(words)} "
        for name, (_, category) in BRANDS.items():
            if f" {name} " in joined or (len(name) > 4 and f" {name}" in joined):
                return category
        for category, known in CATEGORIES.items():
            for word in known.split():
                known_word = word.replace("_", " ")
                if f" {known_word} " in joined or (len(word) > 5 and f" {known_word}" in joined):
                    return category
    return "Otros"


def tidy(raw: str) -> str:
    text = PROCESSOR.sub("", " ".join(raw.split()))
    flat = plain(text)
    for name, (shown, _) in BRANDS.items():
        if re.match(rf"{re.escape(name)}(?:\b|s\b)", flat) or (len(name) > 5 and name in flat):
            return shown
    text = re.split(r"[*\\]", text)[0] if len(re.split(r"[*\\]", text)[0].strip()) > 2 else re.sub(r"[*\\]", " ", text)
    text = re.sub(r"\b\d{4,}\b", "", text).strip(" -.,/")
    for pattern in (COUNTRY, CITIES):
        cut = pattern.search(fold(text).lower())
        if cut and cut.start() > 2:
            text = text[:cut.start()]
    words = text.split()
    if text.isupper() or text.islower():
        words = [w.upper() if w.lower() in ACRONYMS else w.lower() if i and w.lower() in SMALL_WORDS else
                 w[:1].upper() + w[1:].lower() for i, w in enumerate(words)]
    return " ".join(words)[:40].strip(" -.,/")


def given_name(full: str) -> str:
    words = full.split()
    return next((w for w in words if plain(w) in GIVEN_NAMES), " ".join(words[:2]))


def sounds_like_a_person(label: str) -> bool:
    return any(word in GIVEN_NAMES for word in plain(label).split())


def short_name(full: str) -> str:
    words = re.findall(r"(?:\b(?:de|del|la|las|los|san|santa)\s+)*\S+", full, re.I)
    first = next((i for i, w in enumerate(words) if plain(w) in GIVEN_NAMES), None)
    if first is None or len(words) < 3:
        return full
    return f"{words[first]} {words[0] if first else words[2] if len(words) > 3 else words[1]}"


def shape_of(subject: str, lines: list[str]) -> str:
    def hide(m: re.Match) -> str:
        word = m[0]
        if word.isdigit():
            return "0" * len(word)
        if plain(word) in SAFE_WORDS:
            return word
        return "".join("0" if c.isdigit() else "X" if c.isupper() else "x" for c in word)
    return "\n".join(re.sub(r"\w+", hide, line)[:200] for line in [subject, *lines[:40]])


def _kind_of(lines: list[str]) -> str:
    vague = ""
    for line in lines:
        kind = next((kind for kind, rule in KINDS if rule.search(fold(line))), "")
        if kind and kind not in VAGUE:
            return kind
        vague = vague or kind
    return vague


def _amount(subject: str, fields: dict[str, str], prose: list[str]) -> tuple[float | None, float | None]:
    if "amount" in fields:
        return amounts_in(fields["amount"])
    for line in [subject, *prose]:
        flat = fold(line)
        for m in MONEY.finditer(flat):
            if not re.search(r"\b(?:saldo|cupo|comision|costo|iva|minimo|maximo)\b[^$\d]{0,30}$", flat[:m.start()], re.I):
                return amounts_in(m[1] or m[2])
    return None, None


def _without_promotion(subject: str, fields: dict[str, str], prose: list[str]) -> list[str] | None:
    kept = [part for line in prose for part in SENTENCE.split(line) if not PROMOTION.search(fold(part))]
    happened = [fold(part) for part in [subject, *kept] if HAPPENED.search(fold(part))]
    is_notice = {"merchant", "ref"} & fields.keys() or any("amount" in fields or MONEY.search(part) for part in happened)
    return kept if is_notice and {"date", "account"} & fields.keys() else None


def read(subject: str, markup: str, sent: datetime, tz: ZoneInfo) -> tuple[str, dict]:
    lines = lines_of(markup)
    whole = fold("\n".join([subject, *lines]))
    if (CODE_IN_SUBJECT.search(NOT_A_SECRET.sub(" ", fold(subject))) or CODE_ON_ITS_OWN.search(NOT_A_SECRET.sub(" ", whole))
            or ONE_TIME_CODE.search(NOT_A_SECRET.sub(" ", " ".join(whole.split())))):
        return "code", {}
    fields, prose = fields_of(lines)
    prose = [line for line in prose if not FOOTER.match(fold(line))]
    told = fold("\n".join([subject, *prose]))
    if FAILED.search(told) or NOT_YET.search(told) or NOT_A_MOVEMENT.search(fold(subject)):
        return "ignored", {}
    if PROMOTION.search(told):
        prose = _without_promotion(subject, fields, prose)
        if prose is None:
            return "ignored", {}
    amount, other = _amount(subject, fields, prose)
    kind = _kind_of([subject, fields.get("type", ""), *prose])
    if not amount:
        return "ignored", {}
    if kind in ("", "transfer"):
        kind = ("in" if "sender" in fields else "out" if "receiver" in fields else
                "purchase" if {"merchant", "spot"} & fields.keys() else
                "cash" if "place" in fields and "cajero" in told.lower() else kind)
    if kind in ("", "transfer"):
        return ("unread", {"shape": shape_of(subject, lines)}) if MOVEMENT.search(told) else ("ignored", {})
    move = {**_move(kind, amount, subject, fields, prose, lines), "other": other}
    move["at"], move["exact"] = moment_of("\n".join([fields.get("date", ""), fields.get("clock", ""), *prose]), sent, tz)
    if not move.pop("named"):
        move["shape"] = shape_of(subject, lines)
    return "move", move


def _move(kind: str, amount: float, subject: str, fields: dict[str, str], prose: list[str], lines: list[str]) -> dict:
    text = ". ".join([subject, *prose])
    told = re.search(r"\bconcepto(?: de)?:?\s+([^.;$]{3,60})", fold(text), re.I)
    concept = fields.get("concept") or (text[told.start(1):told.end(1)].strip() if told else "")
    concept = concept if _is_name(concept) else ""
    left = re.search(r"\bsaldo\b[^$\d.]{0,30}(?:usd|us\$|\$)\s*(\d[\d.,]*)", fold(text), re.I)
    balance, unsure = amounts_in(fields.get("balance") or (left[1] if left else ""))
    ways = {
        "purchase": (fields.get("merchant") or fields.get("receiver"), "en|a favor de|a", "Compra con tarjeta"),
        "refund": (fields.get("merchant") or fields.get("sender"), "en|de", "Reverso"),
        "service": (fields.get("service") or fields.get("merchant") or fields.get("receiver"), "de|a|a favor de",
                    "Débito automático"),
        "debit": (fields.get("merchant") or fields.get("receiver") or fields.get("service") or concept, "por concepto de|a",
                  "Débito"),
        "payment": (fields.get("merchant") or fields.get("receiver") or fields.get("service") or concept, "a|en|de",
                    "Pago"),
        "out": (fields.get("receiver"), "a favor de|a nombre de|a la cuenta de|a|para", "Transferencia"),
        "in": (fields.get("sender"), "", "Depósito"),
        "cash": ("Retiro", "", "Retiro"), "own": ("Entre tus cuentas", "", ""), "saving": ("Ahorro", "", ""),
        "card": ("Pago de tarjeta", "", ""),
    }
    raw, links, fallback = ways[kind]
    way = "transfer" if kind in ("in", "out") else kind
    if not raw and kind == "in":
        raw = _sender_in_prose(text)
    if not raw and links:
        raw = next(iter(_prose_names(text, links)), "")
    if not raw and kind == "purchase" and re.match(r"[^\W\d]", fields.get("spot", "")):
        raw = fields["spot"]
    if not raw and kind == "out":
        raw = fields.get("bank", "")
    if raw and kind in ("in", "out") and _same_person(raw, lines):
        way, kind, raw = kind, "own", "Entre tus cuentas"
    salary = kind == "in" and bool(SALARY.search(fold(f"{concept} {text}")))
    label = "Sueldo" if salary else tidy(raw) if raw else ""
    known = category_of(raw or "")
    person = kind in ("in", "out") and not salary and bool(label) and known == "Otros" and not COMPANY.search(plain(label))
    category = known
    if kind == "out" and known == "Otros":
        guessed = category_of(concept)
        category = guessed if guessed != "Otros" else "Transferencias"
    elif known == "Otros":
        category = category_of(concept)
    credit = bool(re.search(r"tarjeta de credito", fold(text), re.I))
    return {"kind": {"purchase": "spend", "service": "spend", "debit": "spend", "payment": "spend", "out": "spend"}.get(
                kind, kind),
            "amount": amount, "label": label or fallback, "named": bool(label), "person": person, "salary": salary,
            "concept": concept[:80], "category": category,
            "via": "credit" if credit else way,
            "balance": None if unsure else balance,
            "ref": re.sub(r"\D", "", fields.get("ref", ""))[-12:]}


def _same_person(name: str, lines: list[str]) -> bool:
    words = sorted(plain(name).split())
    if len(words) < 3:
        return False
    greeting = re.compile(r"^(?:hola|buen[oa]s? \w+|estimad[oa]s?(?: a)?|senora?|sra?|cliente)\s+")
    seen = sum(sorted(greeting.sub("", plain(line)).split()) == words for line in lines)
    return seen > (1 if name in lines else 0)

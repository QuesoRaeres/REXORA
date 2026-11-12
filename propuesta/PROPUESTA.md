# REXORA Web — Propuesta de comercio electrónico automotriz

**Entrega 1 · Fases 1 (Análisis) y 2 (Propuesta), con avance de la Fase 3 (Diseño)**
Fecha: 11 de noviembre de 2026
Estado: propuesta para revisión. No se modificó REXORA, su base de datos ni su lógica. No hay código de implementación.

Documento visual complementario: [tablero-diseno.html](tablero-diseno.html) (paleta, tipografía, componentes y esquemas de pantallas).

---

## Índice

1. Diagnóstico de integración con REXORA
2. Identidad visual
3. Arquitectura de navegación
4. Página de inicio (estructura detallada)
5. Catálogo y ficha de producto
6. Flujo de compra y pedidos
7. Experiencia de usuario, estados y microinteracciones
8. Plan de desarrollo por etapas
9. Decisiones que necesito que tomes

---

## 1. Diagnóstico de integración con REXORA

### 1.1 Qué es REXORA hoy (comprobado)

| Aspecto | Lo que encontré |
|---|---|
| Servidor | Python + Flask 3.1.3, servido con waitress. Escucha **solo en 127.0.0.1:8088** (uso interno). |
| Base de datos | Un solo archivo SQLite: `data/rexora.sqlite3`, 60 tablas. `schema.sql` es solo el núcleo; los módulos crean sus propias tablas al iniciar. |
| Seguridad | Sesión obligatoria en **todas** las rutas `/api/*`, cookies HttpOnly + SameSite Strict, CSRF, scrypt, límite de intentos, auditoría inmutable. **No hay ninguna ruta pública.** |
| Frontal | HTML/CSS/JS sin framework (`static/`). Identidad verde (`--rx-green: #126044`) con modo oscuro. |
| Dinero | En centavos (enteros). Precios al público con IVA incluido. |
| Buscador | Muy avanzado: diccionario propio (`data/diccionario.json`), vehículos y alias (`vehiculos.json`), generaciones VW, autocorrector fonético, y consultas **en vivo** a ~20 catálogos y 2 tiendas de proveedores. |

Volumen actual (solo conteos, sin leer datos): 13 artículos (12 activos), 10 con imágenes, 12 con precio de proveedor, **1 con precio de venta fijo**, 26 códigos alternos, 1 equivalencia registrada, 6 clientes, 8 pedidos de cliente.

### 1.2 Módulos reutilizables y cómo

| Módulo REXORA | Tablas / archivos | ¿Reutilizable para la web? | Cómo |
|---|---|---|---|
| **Artículos** | `articles`, `article_codes`, `article_images` | Sí, es la fuente del catálogo | Solo una **proyección pública** de campos seleccionados (ver 1.3). |
| **Inventario** | `receipts`, `balances`, `units`, `locations` | Solo el **total** | La existencia es `SUM(balances.quantity)` por artículo. A la web solo llega un rango: *Disponible / Últimas piezas / Sobre pedido*. Nunca ubicaciones, lotes, facturas ni tokens QR. |
| **Precios** | `articles.sale_price_cents`, `price_cents`, `supplier_pricing.py`, `sales.sale_price()` | Solo el **resultado** | El precio público es lo que devuelve `sale_price()`: precio fijo o fórmula del proveedor preferido. **`price_cents` es precio de proveedor (base de costo) y nunca debe salir.** Si el resultado es `sin_precio` o `sin_formula`, la web muestra «Solicitar cotización». |
| **Equivalencias** | `article_equivalents`, `catalog_facts.py` | Sí, con cuidado | Las equivalencias **registradas en REXORA** (confirmadas por el negocio) se publican. Las que vienen de catálogos externos se muestran como «según el fabricante», nunca como confirmadas. |
| **Catálogo de vehículos** | `vehiculos.json`, `data/generaciones_vw.json`, motores en `diccionario.json` | Sí | Vocabulario del selector de vehículo y del buscador (marcas, modelos, alias, «chevy», «bocho», generaciones A4/MK4). No contiene datos privados. |
| **Buscador inteligente** | `static/assist.js`, `catalog_search.py` | **Parcial** | Se reutiliza la **lógica de corrección y alias** (portada al buscador web). **No** se exponen las consultas en vivo a catálogos y proveedores: generan carga a sitios ajenos, dependen de sus condiciones de uso y mostrarían piezas que no vendemos. |
| **Clientes** | `customers`, `customer_types` | Más adelante | Una cuenta web **no** es automáticamente un cliente REXORA. Se vincula por teléfono/correo con confirmación del personal (REXORA ya avisa de duplicados). Los campos de consentimiento (`send_whatsapp`, `marketing_email`…) sirven de modelo para los de la web. |
| **Pedidos** | `quick_items (kind='pedido')`, `customer_orders`, `order_log`, `order_messages`, `PEDIDOS.md` | Sí, como **modelo** | El flujo *Por pedir → Pedido al proveedor → Llegó → Entregado*, el anticipo sugerido del 50 % y los avisos son exactamente lo que necesita «Mis pedidos». La web los refleja; no los duplica. |
| **Ventas** | `sales`, `sale_lines`, `sale_payments` | No directamente | La venta se cierra en REXORA (caja, ticket, corte). La web genera **solicitudes de pedido**; el cobro final y el ticket siguen en el mostrador hasta que exista pasarela de pago. |
| **Cotizaciones** | `sales.status='cotizacion'`, folio `C-` con vigencia | Sí, como modelo | «Solicitar cotización» de la web se convierte en una cotización REXORA que captura el personal. |
| **Lo que no se vendió** | `lost_demand` | Sí, muy valioso | Las búsquedas web sin resultado son demanda perdida. Exportarlas permite decidir qué publicar o comprar. |
| **Avisos** | `ticket_delivery.py`, WhatsApp Business API, SMTP | Como modelo | La web necesita su **propia** configuración de envío; no comparte credenciales con REXORA. |
| **Proveedores** | `suppliers`, `proveedor_config`, `source_*` | **No** | Información privada. Nada de esto llega a la web. |
| Historial / auditoría | `movements`, `audit`, `stock_adjustments` | **No** | Internos. |

### 1.3 Separación de datos: públicos vs. internos

**Campos que pueden publicarse** (de `articles`, después de revisión):

| Campo REXORA | Uso público | Observación |
|---|---|---|
| `name` / descripción compuesta | Nombre del producto | La descripción interna está en mayúsculas y abreviada («MARCA VW FILTRO ACEITE JETTA…»). Conviene un **nombre público** redactado para clientes. |
| `brand` | Marca del fabricante | — |
| `key` | **Número de parte público** | Es la clave del fabricante. Sí se muestra. |
| `alt_key`, `article_codes` | Códigos alternos para búsqueda | Revisar: algunos pueden ser internos. Publicar solo los marcados como públicos. |
| `part_type` | Categoría | Se mapea a la taxonomía de la tienda. |
| `vehicle_make`, `applications` | «Aplicación según fabricante» | Texto libre. **No es compatibilidad verificada.** |
| `characteristics`, datos de `catalog_facts` | Especificaciones técnicas | — |
| `images_json`, `article_images` | Fotos | Ver advertencia 1.5. |
| `sale_price()` | Precio con IVA | Solo el resultado. |
| Existencia total | Disponibilidad en rango | No el número exacto (decisión pendiente, ver §9). |
| `article_equivalents` | Equivalencias confirmadas | — |

**Nunca se publican:** `sku` (código interno `RX-…`), `price_cents`, `price_source`, `price_job_id`, `source_ref`, `preferred_supplier_id`, `min_stock`, `max_stock`, `default_location_id`, `barcode`, `is_demo` (los artículos de prueba se excluyen), `cost_cents` de ventas rápidas y pedidos, `order_quotes` (costos), todas las tablas de proveedores, recepciones, facturas, lotes, ubicaciones, tokens QR, movimientos, auditoría, usuarios, sesiones, caja, y `pos_settings` (contiene credenciales SMTP y WhatsApp).

### 1.4 Arquitectura de integración recomendada

```
 ┌──────────────── RED INTERNA ────────────────┐        ┌────────────── INTERNET ──────────────┐
 │                                              │        │                                       │
 │  REXORA (sin cambios)                        │        │  REXORA Web (C:\REXORA_WEB)           │
 │  127.0.0.1:8088  ·  rexora.sqlite3           │        │  Servidor propio · base propia        │
 │        │                                     │        │   ├─ catalogo_publico (solo lectura)  │
 │        │ lectura en modo solo-lectura        │        │   ├─ compatibilidades verificadas     │
 │        ▼                                     │  ───►  │   ├─ cuentas de clientes web          │
 │  Publicador (script en REXORA_WEB)           │ archivo│   ├─ carritos y solicitudes de pedido │
 │  genera catalogo-publico.json  ─────────────────────► │   └─ mensajes de contacto             │
 │  (solo campos públicos + precio + rango)     │        │                                       │
 │                                              │  ◄───  │  Exporta solicitudes nuevas           │
 │  Personal captura/importa en REXORA  ◄──────────────── │  (archivo o panel interno)            │
 └──────────────────────────────────────────────┘        └───────────────────────────────────────┘
```

Por qué así:

1. **REXORA nunca se expone a internet.** Hoy está diseñado para uso interno (127.0.0.1, sesiones de personal). Abrirlo al público multiplicaría el riesgo sobre caja, costos y proveedores.
2. **No se duplica información.** REXORA sigue siendo la única fuente de artículos, precios y existencias. La web guarda solo lo que REXORA no tiene: cuentas web, carritos, compatibilidades curadas y solicitudes.
3. **Un solo sentido por flujo.** Catálogo: REXORA → web. Pedidos: web → REXORA. Así es fácil auditar qué salió y qué entró.
4. **El publicador vive en REXORA_WEB** y abre la base con `mode=ro` (solo lectura). No modifica REXORA. Aplica una **lista blanca** de campos: si mañana REXORA agrega una columna, no se publica hasta que alguien la apruebe.
5. **Etapa futura (requiere tu autorización para tocar REXORA):** una ruta interna en REXORA para importar solicitudes web como pedidos `PD-` o cotizaciones `C-`, y avisos de cambio de estado de vuelta a la web.

### 1.5 Riesgos y vacíos detectados

| # | Hallazgo | Impacto | Propuesta |
|---|---|---|---|
| 1 | **No existe compatibilidad vehicular estructurada.** `applications` es texto extraído. | No podemos afirmar «compatible con tu vehículo» con los datos actuales. | Nueva tabla **en la web** `compatibilidad_verificada` (artículo × marca × modelo × años × versión × motor × fuente × quién verificó × fecha). Lo no verificado se muestra como «Aplicación según fabricante». |
| 2 | **Catálogo pequeño** (12 artículos activos, 1 con precio fijo). | Una tienda con 12 productos se ve vacía. | Lanzar con enfoque **«cotiza tu pieza»**: buscador por vehículo que, si no hay producto publicado, crea una solicitud de cotización. El catálogo crece por curación. |
| 3 | Las **fotos** son enlaces a sitios de catálogos y proveedores. | Pueden desaparecer, cargar lento o no estar autorizadas para uso comercial en otro sitio. | Fotografía propia con fondo uniforme, o confirmar permiso por marca. Mientras tanto, un marcador neutro «Foto no disponible», nunca una imagen inventada. |
| 4 | **Precio por fórmula** depende del precio de proveedor consultado en una fecha (`price_checked`). | El precio publicado puede estar desactualizado. | Publicar precio solo si es fijo o si la consulta es reciente (umbral configurable, p. ej. 7 días). Si no, «Precio por confirmar». |
| 5 | REXORA **no tiene módulo de envíos** ni facturación CFDI (está en pendientes). | No se puede prometer entrega a domicilio automática ni factura inmediata. | Fase inicial: recolección en tienda y entrega local acordada. Se capturan datos fiscales, se aclara que la factura se emite después. |
| 6 | No hay **pasarela de pago**. | No hay cobros en línea. | Fase inicial sin cobro en línea: pago en tienda o transferencia confirmada por el personal. Pasarela solo después de definir controles (§8, Etapa 5). |
| 7 | SQLite único con escrituras concurrentes del mostrador. | Una web que escriba en esa base podría bloquear ventas. | La web **nunca escribe** en `rexora.sqlite3`. |

---

## 2. Identidad visual

### 2.1 Concepto: «Taller de precisión»

Una tienda que se siente como un buen mostrador de refacciones: ordenada, técnica y confiable. La referencia no son las marcas deportivas, sino la **instrumentación automotriz**: tableros claros, números legibles, señales de color con significado preciso. Mucho blanco, texto grafito, líneas finas grises y un solo color de acción.

### 2.2 Paleta

| Rol | Token | Claro | Oscuro | Uso |
|---|---|---|---|---|
| Fondo | `--bg` | `#FFFFFF` | `#0F1214` | Página |
| Superficie | `--surface` | `#F5F6F7` | `#171B1E` | Bandas de sección, fondo de fotos |
| Línea | `--line` | `#E3E5E8` | `#2A3035` | Bordes de tarjetas, divisores |
| Texto principal | `--ink` | `#16191C` (grafito) | `#ECEEF0` | Títulos, precios |
| Texto secundario | `--ink-2` | `#5B636B` | `#9AA3AB` | Marca, metadatos |
| Naranja señal (marca) | `--brand` | `#E4570F` | `#F07A3A` | Punto del logotipo, anillo de foco, ilustraciones y superficies grandes |
| **Acento de acción** | `--accent` | `#C94A0A` | `#F07A3A` | Botón principal, enlaces, pestaña activa |
| Acento hover | `--accent-strong` | `#A33C08` | `#F59A66` | Estado hover/active |
| Disponible | `--ok` | `#1B7F4B` | `#4CC38A` | Siempre con ícono ✓ y texto |
| Sobre pedido | `--warn` | `#7A5600` (ámbar) | `#E3B341` | Siempre con ícono de reloj y texto |
| Error / agotado | `--danger` | `#A8262F` (carmesí) | `#F27B83` | Validación, errores |
| Información | `--info` | `#2F5FA8` | `#7FA8E8` | «Aplicación según fabricante» |

**Decisión del acento: naranja señal (elegido el 11 nov 2026).**
- **Lenguaje automotriz.** El naranja es el color de las señales de seguridad, los testigos del tablero y las herramientas de taller. Se asocia de inmediato con el sector y aporta energía comercial sin caer en el rojo «deportivo».
- **Grafito + naranja** forman un par de alto contraste: el encabezado oscuro hace que el botón de compra sea lo primero que se ve.
- **Dos tonos por legibilidad.** `#E4570F` con texto blanco solo alcanza 3.7:1 de contraste, insuficiente para letras de botón. Por eso las acciones usan el tono más profundo `#C94A0A` (4.7:1, cumple AA), y el naranja vivo se reserva para el logotipo, el foco y los elementos grandes. En modo oscuro el botón es `#F07A3A` con texto grafito (6.8:1).
- **Colores de estado reacomodados.** Con un acento naranja, el antiguo naranja de «sobre pedido» y el rojo de error se confundían con los botones. Ahora «sobre pedido» es **ámbar** `#7A5600` y el error es **carmesí** `#A8262F`. Además, ningún estado depende solo del color: siempre lleva ícono y texto.
- **Relación con el sistema interno.** REXORA interno conserva su verde. La tienda tiene identidad propia hacia el cliente; el logotipo y el nombre mantienen la continuidad. El verde queda solo como color semántico de «disponible».

Regla de proporción: 85 % neutros, 10 % grafito sólido (encabezado y pie), 5 % acento. Sin gradientes, sin brillos. Sombras solo en elementos flotantes (menú, carrito lateral, modal): `0 8px 24px rgb(16 20 24 / .08)`.

### 2.3 Tipografía

| Uso | Fuente | Por qué |
|---|---|---|
| Títulos | **Archivo** (ancho *SemiExpanded*, 600–700) | Proporciones anchas que recuerdan la rotulación automotriz e industrial, sin ser «deportiva». |
| Texto e interfaz | **Inter** (400–600) | Muy legible en tamaños pequeños, ideal para tarjetas compactas y formularios. Cifras tabulares para precios. |
| Números de parte | **IBM Plex Mono** (500) | En un número de parte, confundir `0/O`, `1/I/l` o `5/S` es un error de compra. Una monoespaciada los distingue y hace que la clave se vea como dato técnico. |

Las tres son de licencia libre (SIL OFL) y se **alojan en el propio servidor** (archivos `woff2` reducidos a caracteres en español), sin depender de Google ni instalar paquetes.

Escala (base 16 px, razón 1.25): 12 · 14 · 16 · 20 · 25 · 31 · 39. Precios en Inter 600 con `font-variant-numeric: tabular-nums` para que no «bailen» al cambiar cantidades.

### 2.4 Iconografía

- Un solo juego de íconos de **trazo de 1.5 px, esquinas redondeadas, retícula de 24 px** (estilo Lucide, licencia ISC). Se copian como SVG en el proyecto; no se instala la librería.
- Íconos de categorías propios en el mismo estilo: frenos (disco y caliper), suspensión (amortiguador), motor, filtros, encendido (bujía), eléctrico (batería), enfriamiento (radiador), transmisión/embrague, dirección, carrocería/iluminación.
- Ningún ícono va sin texto en acciones importantes.

### 2.5 Fotografía

- Fondo **uniforme gris muy claro `#F5F6F7`**, pieza centrada ocupando ~80 %, sombra de contacto suave, formato cuadrado 1:1 a 1200 px, WebP.
- Mismo ángulo por categoría (p. ej., balatas siempre en 3/4).
- Sin foto: marcador neutro con el ícono de la categoría y «Foto no disponible». Nunca una foto de otra pieza.

### 2.6 Forma y espacio

- Radios: 6 px (campos, chips), 10 px (tarjetas, botones), 14 px (modales).
- Retícula de 8 px. Contenedor máximo 1280 px.
- Tarjetas con borde de 1 px `--line` en lugar de sombra: más limpias y se leen mejor en grupo.
- Botón principal de 44 px de alto (táctil), secundario con borde, terciario solo texto.

---

## 3. Arquitectura de navegación

### 3.1 Mapa del sitio

```
Inicio  /
├── Catálogo  /refacciones
│   ├── Por categoría  /refacciones/frenos, /refacciones/frenos/balatas
│   ├── Por marca del fabricante  /marcas/{marca}
│   ├── Por vehículo  /vehiculo/{marca}/{modelo}/{año}
│   └── Resultados de búsqueda  /buscar?q=…
├── Ficha de producto  /refaccion/{marca}-{numero-de-parte}
├── Marcas  /marcas
├── Cotizar una pieza  /cotizar
├── Carrito  /carrito   (también como panel lateral)
├── Compra  /compra/entrega → /compra/datos → /compra/pago → /compra/confirmacion
├── Mi cuenta  /cuenta
│   ├── Mis pedidos  /cuenta/pedidos  →  /cuenta/pedidos/{folio}
│   ├── Mis cotizaciones  /cuenta/cotizaciones
│   ├── Mi garaje (vehículos guardados)  /cuenta/garaje
│   └── Datos y facturación  /cuenta/datos
├── Seguimiento sin cuenta  /seguimiento  (folio + teléfono)
├── Contacto  /contacto
└── Páginas de apoyo: Envíos y recolección, Garantías y devoluciones, Formas de pago,
    Preguntas frecuentes, Aviso de privacidad, Términos y condiciones
```

**Por qué la URL de producto es `{marca}-{numero-de-parte}`:** así es como busca un mecánico en Google («brembo p06036»). No incluye el SKU interno.

### 3.2 Navegación global

- **Encabezado fijo (64 px, grafito):** logotipo · buscador principal (ocupa el centro) · «Mi vehículo» · cuenta · carrito con contador.
- **Barra de categorías (debajo, blanca):** Frenos · Suspensión · Motor · Filtros · Encendido · Eléctrico · Enfriamiento · Embrague · Dirección · Todas ▾. El menú «Todas» abre un panel con subcategorías.
- **Teléfono:** el encabezado se reduce a logotipo + carrito; el buscador queda debajo, siempre visible; las categorías pasan a un menú lateral. Barra inferior con *Inicio · Buscar · Mi vehículo · Pedidos · Carrito*.
- **WhatsApp:** botón discreto en la ficha y en el carrito, no flotando encima de todo (tapa contenido en teléfonos).

---

## 4. Página de inicio — estructura detallada

Orden pensado según lo que busca la persona: primero **encontrar la pieza**, luego **confiar**, luego **explorar**.

| # | Sección | Contenido | Justificación |
|---|---|---|---|
| 1 | **Encabezado** | Logotipo, buscador, Mi vehículo, cuenta, carrito. | Siempre disponible. |
| 2 | **Barra de categorías** | 9 categorías + «Todas». | Navegación para quien explora. |
| 3 | **Bloque principal: «¿Qué necesita tu vehículo?»** | A la izquierda, título corto y el **selector de vehículo** en una línea: Marca → Modelo → Año → Versión → Motor → *Buscar piezas*. A la derecha, pestañas para cambiar el modo: *Por vehículo · Por número de parte · Por nombre*. Debajo, «¿No sabes tu versión o motor? Te ayudamos» (abre asesoría). | El buscador es el producto. En lugar de un carrusel publicitario, la primera pantalla resuelve la tarea principal. |
| 4 | **Franja de confianza** | 4 elementos en línea, con ícono: *Compatibilidad revisada por expertos · Recoge en tienda · Asesoría por WhatsApp · Precios con IVA incluido*. | Responde de inmediato las dudas que frenan una compra de refacciones. |
| 5 | **Categorías principales** | Retícula de 8–10 tarjetas con ícono de línea y nombre; en teléfono, carrusel horizontal. | Atajo visual. |
| 6 | **Productos destacados** | 4–8 tarjetas compactas elegidas por el negocio. | Solo productos con precio y disponibilidad publicados. |
| 7 | **Si guardaste un vehículo: «Para tu Jetta 2012 2.0»** | Productos con compatibilidad verificada para ese vehículo. Se oculta si no hay vehículo o resultados. | Personalización útil, sin cuenta. |
| 8 | **Más vendidos** | Basado en ventas reales (cuando exista el dato publicado). Si aún no hay suficientes, la sección no aparece. | No inventamos popularidad. |
| 9 | **Marcas** | Fila de logotipos en gris, a color al pasar el cursor. Solo marcas que realmente se manejan. | Confianza por asociación; los logotipos requieren permiso de uso de cada marca. |
| 10 | **«¿No encuentras tu pieza?»** | Banda grafito: «Cotízala con nosotros. Respondemos en horario de atención.» Botones *Solicitar cotización* y *Escribir por WhatsApp*. | Convierte la búsqueda fallida en venta. Clave con un catálogo pequeño. |
| 11 | **Cómo funciona** | 3 pasos: Busca por tu vehículo → Confirma compatibilidad y precio → Recoge o recibe. Incluye nota sobre pedidos con anticipo. | Explica el modelo, sobre todo el «sobre pedido». |
| 12 | **Pie de página** | 4 columnas: Tienda (categorías, marcas), Ayuda (envíos, garantías, pagos, preguntas), Empresa (contacto, horarios, ubicación con mapa estático), Legal (privacidad, términos). Teléfono, correo, WhatsApp, horario. Formas de pago aceptadas. | Completo y útil. |

Se descartan a propósito: carrusel automático (se ignora y mueve el contenido), contadores de urgencia falsos («¡solo hoy!»), animaciones decorativas grandes.

---

## 5. Catálogo y ficha de producto

### 5.1 Buscador inteligente

**Un solo campo que entiende lo que escribes**, con lógica tomada del asistente de REXORA (alias, autocorrector fonético, generaciones VW):

| Si escribes… | El buscador detecta | Resultado |
|---|---|---|
| `p06036`, `W 712/95`, `03C115561H` | Número de parte (letras + números) | Coincidencia exacta primero; luego equivalencias confirmadas; luego «según el fabricante». Ignora guiones y espacios. |
| `balatas tsuru 2010` | Pieza + vehículo + año | Catálogo filtrado por categoría y vehículo. |
| `bosch` | Marca de fabricante | Página de marca con sus categorías. |
| `chevy`, `jetta a4`, `bocho` | Alias / generación | Vehículo reconocido (aparece como chip). |
| `suspencion`, `nisan` | Error de escritura | Corrige y avisa: «Mostrando resultados de *suspensión*. Buscar *suspencion* tal cual». |

**Sugerencias mientras escribes** (panel bajo el campo, en 3 grupos): *Vehículos* · *Categorías* · *Productos* (foto, nombre, número de parte, precio). Teclado completo: ↑ ↓ Enter Esc, y la tecla `/` lleva al buscador.

**Mi vehículo («garaje»)**: el vehículo elegido queda como **chip persistente** en el encabezado («Jetta 2012 · 2.0 L ✕») y filtra todo el catálogo. Se guarda en el navegador sin cuenta y en la cuenta si la hay. Se pueden guardar varios.

**Cuando no hay información suficiente (regla de oro: no inventar):**
- Sin resultados: «No tenemos publicado *bomba de agua para Jetta 2012 2.0*. Lo cotizamos por ti.» Formulario precargado con lo buscado. Se registra como demanda no atendida.
- Vehículo sin versión o motor cuando la pieza depende de ello: «Esta pieza cambia según el motor. Elige tu motor o pide asesoría.»

### 5.2 Página de catálogo

```
┌ Migas: Inicio / Frenos / Balatas ──────────────────────────────────────────────┐
│ Balatas delanteras  ·  48 resultados para  [Jetta 2012 · 2.0 L ✕]              │
├──────────────┬──────────────────────────────────────────────────────────────────┤
│ FILTROS      │ [Disponible ✕] [Brembo ✕]  Limpiar      Ordenar: Relevancia ▾  ▦ ☰│
│ Compatib.    │ ┌──────┐ ┌──────┐ ┌──────┐ ┌──────┐                               │
│ ◉ Verificada │ │ foto │ │ foto │ │ foto │ │ foto │                               │
│ ○ Todas      │ │BREMBO│ │ ...  │ │      │ │      │                               │
│ Disponib.    │ │Nombre│ │      │ │      │ │      │                               │
│ ☑ En tienda  │ │P06036│ │      │ │      │ │      │                               │
│ ☐ Sobre ped. │ │✓ Comp│ │      │ │      │ │      │                               │
│ Fabricante   │ │$ 0.00│ │      │ │      │ │      │                               │
│ ☐ Marca (n)  │ │● Disp│ │      │ │      │ │      │                               │
│ Precio       │ │[Agregar]                                                        │
│ [min]–[max]  │ └──────┘ └──────┘                                                 │
│ Posición     │                                                                   │
│ ☐ Delantera  │                    Cargar más (24 de 48)                          │
└──────────────┴──────────────────────────────────────────────────────────────────┘
```

- **Filtros**: Compatibilidad (solo verificadas / todas), Disponibilidad (en tienda / sobre pedido), Fabricante (con conteo), Precio (rango), y filtros técnicos según la categoría (posición, lado, tipo). En teléfono se abren en un panel inferior con «Ver 48 resultados».
- Cada filtro muestra **cuántos resultados quedan** antes de aplicarse; las opciones que dejarían 0 se atenúan.
- Los filtros activos aparecen como chips arriba de los resultados.
- **Ordenar**: Relevancia · Precio menor · Precio mayor · Disponibles primero · Marca A–Z.
- **Vista**: retícula (predeterminada) o lista (para mecánicos que comparan muchas claves).
- **Paginación**: «Cargar más» con conteo, y URL actualizada para poder compartir o regresar sin perder la posición.

**Tarjeta de producto compacta** (≈ 260 × 390 px):
1. Foto 1:1 sobre gris uniforme.
2. Marca (12 px, mayúsculas, gris).
3. Nombre (14 px, 2 líneas máx.).
4. Número de parte en monoespaciada.
5. Insignia de compatibilidad (solo si hay vehículo elegido): *✓ Compatible verificado* · *ⓘ Según fabricante* · *? Sin información*.
6. Precio (20 px, grafito) con «IVA incluido».
7. Disponibilidad: *● Disponible en tienda* · *◷ Sobre pedido · 2–4 días hábiles* · *Cotizar precio*.
8. Botón *Agregar* (o *Cotizar* si no hay precio).

### 5.3 Ficha de producto

```
┌ Migas ───────────────────────────────────────────────────────────────────────────┐
│ ┌──────────────────────────┐   BREMBO                                              │
│ │                          │   Balatas delanteras cerámicas                        │
│ │        Foto grande       │   No. de parte  P 06 036   [⧉ copiar]                 │
│ │                          │   ┌───────────────────────────────────────────────┐   │
│ └──────────────────────────┘   │ ✓ Compatible con tu Jetta 2012 2.0 L          │   │
│ [▢][▢][▢][▢]  miniaturas        │   Verificado por REXORA · 3 nov 2026          │   │
│                                 │   Cambiar vehículo                            │   │
│                                 └───────────────────────────────────────────────┘   │
│                                 $ 0.00  IVA incluido                               │
│                                 ● Disponible · Recoge hoy en tienda                │
│                                 Cantidad [ − 1 + ]   [ Agregar al carrito ]        │
│                                 [ Pedir asesoría ]  [ WhatsApp ]                   │
├──────────────────────────────────────────────────────────────────────────────────┤
│ Compatibilidad │ Especificaciones │ Equivalencias │ Garantía                       │
│ Tabla: Marca · Modelo · Años · Versión · Motor · Nota · Estado                     │
├──────────────────────────────────────────────────────────────────────────────────┤
│ También necesitas (relacionados: discos, líquido de frenos)                        │
│ Alternativas de otras marcas (equivalencias confirmadas)                           │
└──────────────────────────────────────────────────────────────────────────────────┘
```

**Bloque de compatibilidad (el elemento más importante de la ficha)** — 4 estados, sin ambigüedad:

| Estado | Visual | Texto |
|---|---|---|
| Verificada | Fondo verde muy suave, ícono ✓ | «Compatible con tu *Jetta 2012 2.0 L*. Verificado por REXORA el *fecha*.» |
| Según fabricante | Fondo azul suave, ícono ⓘ | «El fabricante indica: *JETTA 2.0 L 4 CIL 2011–2014*. Aún no lo verificamos. Confirma con un asesor antes de comprar.» |
| No compatible (verificado) | Fondo rojo suave, ícono ✕ | «No corresponde a tu vehículo.» + enlace a alternativas compatibles. |
| Sin información | Fondo gris, ícono ? | «No tenemos información de compatibilidad para tu vehículo.» + *Pedir asesoría*. |
| Sin vehículo elegido | Selector en línea | «¿Para qué vehículo es? Elige y te decimos si es compatible.» |

**Precio y disponibilidad — lo que el cliente necesita saber, en una línea cada cosa:**
- *Disponible en tienda* → «Recoge hoy» (si es antes de la hora de corte) o «Recoge mañana».
- *Sobre pedido* → «Llega en 2–4 días hábiles (estimado). Requiere anticipo del 50 %.» El tiempo y el porcentaje vienen de la configuración del negocio; nunca son inventados.
- *Sin precio confirmado* → el botón principal cambia a **Solicitar cotización**.

**Pestañas:**
- *Especificaciones*: tabla de dato/valor (medidas, material, posición, sensor…) de `characteristics` y fichas del fabricante.
- *Equivalencias*: «Confirmadas por REXORA» y, separado, «Publicadas por el fabricante». Cada una enlaza a su ficha si la tenemos.
- *Garantía y devoluciones*: política del negocio.

**Asesoría**: abre un modal corto (nombre, teléfono, vehículo precargado, número VIN opcional, mensaje). El VIN es la forma más segura de confirmar una pieza; se explica por qué se pide.

---

## 6. Flujo completo de compra y pedidos

### 6.1 Flujo general

```
Buscar ─► Ficha ─► Agregar ─► Carrito ─► Entrega ─► Datos ─► Pago ─► Confirmación ─► Mis pedidos
                          │                                     │
                          └─► Sin precio: Solicitar cotización ─┴─► Cotización respondida ─► Carrito
```

### 6.2 Carrito

- **Panel lateral** al agregar (no saca al usuario de la página) y página completa `/carrito`.
- Cada renglón: foto, marca, nombre, número de parte, vehículo para el que se compró, disponibilidad, precio unitario, cantidad (− +), subtotal, *Eliminar* (con **«Deshacer»** durante 5 s en lugar de pedir confirmación).
- **Agrupado por disponibilidad**: «Disponible en tienda» y «Sobre pedido». Así el cliente entiende que puede haber dos tiempos de entrega y que el sobre pedido requiere anticipo.
- Resumen: Subtotal · Envío (o «Recoge gratis») · **Total con IVA** · **Anticipo hoy** (si aplica) · Resto al recoger.
- Si un producto cambió de precio o disponibilidad desde que se agregó, se marca en el renglón: «El precio cambió de $X a $Y».
- Artículos sin precio pasan a «Para cotizar» y generan una solicitud aparte.
- Carrito sin cuenta (en el navegador) que se une al iniciar sesión.

### 6.3 Compra en 4 pasos (sin obligar a crear cuenta)

| Paso | Contenido | Validación |
|---|---|---|
| **1. Entrega** | *Recoger en tienda* (dirección, horario, «listo hoy» o fecha estimada) · *Entrega local* (solo si el negocio la habilita: zonas y costo configurables) · *Paquetería* (etapa posterior). | Código postal contra zonas de entrega. |
| **2. Datos** | Nombre, teléfono (10 dígitos), correo, ¿requiere factura? (RFC, razón social, régimen, CP fiscal, uso CFDI: los mismos campos que ya usa REXORA en `customers`). Autorizaciones de aviso por WhatsApp y correo, por separado, sin marcar de inicio. Opción «Crear cuenta con estos datos». | Validación al salir del campo, no mientras se escribe. RFC con formato. |
| **3. Pago** | **Fase inicial (sin cobro en línea):** *Pagar en tienda al recoger* · *Transferencia* (se muestran datos al confirmar; el personal valida el comprobante). Para sobre pedido: el anticipo se paga por transferencia o en tienda antes de pedirlo al proveedor. **Fase posterior:** tarjeta mediante pasarela certificada (§8). | — |
| **4. Revisar y confirmar** | Resumen completo, términos, botón *Confirmar pedido*. | Botón bloqueado mientras se envía; protección contra doble envío (mismo principio que REXORA: misma clave = mismo resultado). |

**Confirmación**: folio web (p. ej. `W-000123`), qué sigue, cuándo y cómo se le avisará, botón de WhatsApp con el folio ya escrito, y enlace a seguimiento.

### 6.4 Estados del pedido (alineados con REXORA)

| Estado web (lo que ve el cliente) | Equivalente en REXORA | Aviso al cliente |
|---|---|---|
| **Recibido** — «Revisamos tu pedido» | (aún no capturado) | Confirmación inmediata |
| **Confirmado** — precios y compatibilidad revisados | Venta en espera / cotización `C-` | Sí |
| **Esperando anticipo** (solo sobre pedido) | PD en *borrador* | Sí, con instrucciones |
| **Lo estamos consiguiendo** | PD *Por pedir* / *Pedido al proveedor* | Sí, con fecha estimada |
| *Con retraso* (marca, no estado) | PD con fecha estimada vencida | Sí, nueva fecha |
| **Listo para recoger** / **En camino** | PD *Llegó · por recoger* / venta pagada | Sí |
| **Entregado** | PD *Entregado* (comprobante `E-`) | Sí |
| **Cancelado** | PD *Cancelado* | Sí, con motivo y reembolso aplicable |

Nunca se muestra el proveedor, el costo ni la referencia del proveedor.

### 6.5 Mis pedidos

- **Lista**: folio, fecha, estado (con color + ícono + texto), total, resumen de productos, siguiente paso («Recoge antes del 20 nov»).
- **Detalle**: línea de tiempo con fechas de cada paso (como la ficha de PD en REXORA, versión pública), productos, pagos registrados y saldo, datos de entrega, botones *Contactar sobre este pedido* y *Volver a comprar*.
- **Seguimiento sin cuenta** con folio + últimos 4 dígitos del teléfono.
- **Notificaciones**: por los canales que el cliente autorizó; en la cuenta, una lista de avisos.

### 6.6 Solicitud de cotización

Formulario: pieza (texto libre), vehículo (selector o texto), número de parte si lo sabe, VIN opcional, foto de la pieza vieja opcional, cantidad, contacto, preferencia de respuesta (WhatsApp / llamada / correo). El cliente ve «Respondemos en horario de atención» con el horario real. La respuesta llega como cotización con vigencia y botón *Agregar al carrito*.

---

## 7. Experiencia de usuario, estados y microinteracciones

### 7.1 Principios

1. **La pregunta del cliente, respondida donde la hace.** Compatible, precio, disponibilidad, tiempo, anticipo: todo en la tarjeta y en la parte alta de la ficha, sin abrir pestañas.
2. **Honestidad sobre los datos.** Cada afirmación de compatibilidad dice su origen. Mejor «no sabemos, te asesoramos» que una devolución.
3. **Nunca un callejón sin salida.** Todo resultado vacío ofrece cotizar o contactar.
4. **Rápido antes que vistoso.** Páginas servidas desde el servidor (buen SEO y carga inicial rápida), imágenes optimizadas, poco JavaScript.

### 7.2 Estados de interfaz

| Estado | Diseño |
|---|---|
| Carga de resultados | Esqueletos con la misma forma que las tarjetas (no un spinner a pantalla completa). Si tarda menos de 300 ms, no se muestra nada para evitar parpadeo. |
| Carga en botón | El botón conserva su ancho; el texto cambia a un indicador pequeño. |
| Sin resultados | Ilustración de línea mínima, qué se buscó, sugerencias (quitar filtro, revisar escritura), *Solicitar cotización* precargada. |
| Error de red | Mensaje en el lugar del contenido: «No pudimos cargar los resultados» + *Reintentar*. Nunca un error técnico crudo. |
| Error de formulario | Mensaje bajo el campo, en rojo con ícono, foco al primer campo con error; el resumen arriba solo si hay varios. |
| Confirmación | Notificación breve abajo (toast) para acciones reversibles; página propia para pedidos. |
| Precio cambió | Aviso en el renglón del carrito, sin bloquear. |
| Sin conexión | Barra superior discreta «Sin conexión»; el carrito sigue guardado. |

### 7.3 Microinteracciones (según la skill emil-design-eng)

Tokens de movimiento comunes:

```
--ease-out:    cubic-bezier(0.23, 1, 0.32, 1)     entradas y respuestas
--ease-in-out: cubic-bezier(0.77, 0, 0.175, 1)    movimientos dentro de la pantalla
--ease-drawer: cubic-bezier(0.32, 0.72, 0, 1)     carrito lateral y panel de filtros
```

| Interacción | Frecuencia | Decisión | Detalle |
|---|---|---|---|
| Sugerencias del buscador | Cientos de veces | **Sin animación** | Aparecen al instante. Es lo que más se usa: cualquier retraso se siente lento. |
| Atajo `/` y navegación con teclado | Muy frecuente | **Sin animación** | Regla: lo que se hace con teclado no se anima. |
| Hover en tarjetas | Decenas | Mínimo | Solo cambia el borde a gris más oscuro, 150 ms `ease`. Sin escalar la tarjeta. Solo en dispositivos con cursor (`hover: hover`). |
| Presionar cualquier botón | Frecuente | Retroalimentación | `scale(0.97)` en `:active`, 120 ms `--ease-out`. Confirma que se tocó. |
| **Agregar al carrito** | Ocasional | Cambio de estado | El botón cambia «Agregar» → «✓ Agregado» con un fundido con leve desenfoque (2 px, 200 ms); el contador del carrito sube con un desplazamiento de 4 px. **Sin** el efecto de «pieza volando al carrito»: distrae y retrasa. Tras 1.5 s el botón vuelve a su estado. |
| Carrito lateral | Ocasional | Animación estándar | Entra desde la derecha `translateX(100%) → 0`, 300 ms `--ease-drawer`; sale en 200 ms (salir más rápido que entrar). Fondo oscurecido solo con opacidad. Se cierra con Esc, clic fuera o deslizando (en teléfono, con velocidad, no solo distancia). |
| Menús desplegables (Todas, Ordenar, Cuenta) | Ocasional | Desde su origen | `scale(0.97) + opacity 0 → 1`, 180 ms, `transform-origin` en el botón que lo abre. Nunca desde `scale(0)`. |
| Modal (asesoría, cotización) | Ocasional | Centrado | `scale(0.96) + opacity`, 220 ms, origen al centro. Foco atrapado dentro, Esc cierra **solo el modal de arriba** si hay varios. |
| Aplicar filtros | Frecuente | Mínimo | Los resultados se reemplazan con un fundido de opacidad de 150 ms. Sin escalonado (sería lento al cambiar filtros seguido). |
| Primera carga de la retícula | Una vez | Escalonado leve | 40 ms entre tarjetas, solo las primeras 8, no bloquea clics. |
| Notificaciones (toasts) | Ocasional | Estilo Sonner | Entran desde abajo con transición (no keyframes, para poder interrumpirse), se apilan, el temporizador se pausa al pasar el cursor o si la pestaña está oculta. |
| Validación de campos | Ocasional | Sutil | El mensaje de error aparece con opacidad + 4 px; **sin sacudir** el campo. |
| Galería de la ficha | Ocasional | Fundido | Cambio de foto con fundido de 200 ms; zoom con lupa al pasar el cursor (solo escritorio). |
| Pasos de la compra | Ocasional | Barra de progreso | El indicador de paso avanza con `transform`, 250 ms. |

Reglas técnicas:
- Solo se animan `transform` y `opacity` (no alto, ancho, márgenes).
- Nunca `transition: all`; siempre propiedades explícitas.
- Ninguna animación de interfaz dura más de 300 ms.
- CSS y Web Animations API nativa. **No se instala** librería de animación.
- **Movimiento reducido** (`prefers-reduced-motion`): se eliminan desplazamientos y escalas; se conservan fundidos cortos de opacidad que ayudan a entender el cambio.

### 7.4 Accesibilidad

- Contraste AA mínimo: grafito sobre blanco ~17:1; texto blanco sobre el naranja de acción `#C94A0A` 4.7:1. El naranja vivo `#E4570F` no se usa para texto pequeño.
- Anillo de foco visible de 2 px en acento con separación de 2 px en todo elemento interactivo.
- Áreas táctiles de 44 × 44 px.
- Estado nunca solo por color (ícono + texto).
- Formularios con etiquetas reales, mensajes de error asociados (`aria-describedby`), avisos de carrito en región `aria-live`.
- Navegación completa con teclado, incluido el buscador y los filtros.

### 7.5 Rendimiento

Objetivo: página de catálogo útil en < 2 s en un teléfono de gama media con 4G. Páginas renderizadas en el servidor, imágenes WebP con tamaños por pantalla y carga diferida, fuentes reducidas y precargadas, JavaScript solo para buscador, carrito, filtros y modales.

---

## 8. Plan de desarrollo por etapas

Propuesta técnica: **mismo lenguaje que REXORA (Python + Flask + waitress, ya conocidos y en uso)** con páginas renderizadas en servidor (Jinja, incluido con Flask), CSS y JavaScript sin framework, y **SQLite propia de la web con búsqueda FTS5** (integrada en SQLite, sin dependencias nuevas). Justificación: cero paquetes nuevos, mismo stack para mantener ambos sistemas, y páginas indexables por Google. Cualquier dependencia adicional se justificará antes de instalarla.

| Etapa | Alcance | Resultado | Requiere tu autorización |
|---|---|---|---|
| **0. Decisiones** | Respuestas de §9, nombre comercial, horario, políticas (garantía, devoluciones, entrega). | Documento de políticas. | Sí |
| **1. Diseño de pantallas** (Fase 3) | Pantallas en alta fidelidad: inicio, catálogo, ficha (escritorio y teléfono), luego carrito, compra y Mis pedidos. Guía de componentes y estados. | Prototipo navegable con datos de ejemplo **marcados como ficticios**. | Sí, para pasar a implementación |
| **2. Base y catálogo público** (Fase 4 inicia) | Estructura del proyecto, sistema de diseño en CSS, encabezado, inicio, catálogo, ficha, buscador. **Publicador** de solo lectura desde REXORA con lista blanca de campos. Panel interno mínimo para nombre público, fotos y compatibilidad verificada. | Catálogo navegable en entorno local. | Sí |
| **3. Cotizaciones y contacto** | Solicitud de cotización, asesoría, contacto, WhatsApp, registro de búsquedas sin resultado. Exportación de solicitudes para el personal. | El canal más útil con catálogo pequeño, funcionando. | — |
| **4. Carrito y pedido sin cobro en línea** | Carrito, compra en 4 pasos, pago en tienda o transferencia, folios, cuenta, Mis pedidos, seguimiento sin cuenta, avisos por correo. | Pedidos web completos con validación manual. | — |
| **5. Pagos en línea** | Elección de pasarela (opciones en México: Mercado Pago, Stripe, Openpay, Conekta), solo con su formulario alojado (la tarjeta nunca toca nuestro servidor), confirmación por webhook firmado, conciliación, reembolsos, pruebas en modo sandbox. | Cobro con tarjeta. | **Sí, con controles de seguridad definidos** |
| **6. Integración con REXORA** | Ruta interna en REXORA para importar pedidos web como PD/cotizaciones y devolver cambios de estado; publicación automática programada. | Sin captura doble. | **Sí: implica modificar REXORA** |
| **7. Lanzamiento** | Alojamiento con HTTPS, respaldos, aviso de privacidad (LFPDPPP), pruebas en dispositivos reales, piloto con clientes conocidos, medición. | Tienda pública. | Sí |

Seguridad transversal desde la Etapa 2: HTTPS, cookies seguras, CSRF, límites de intentos y de envíos de formularios (anti-spam sin CAPTCHA invasivo), validación en servidor, consultas parametrizadas, encabezados de seguridad, registro de auditoría de cambios en el panel interno, y pruebas automatizadas que **fallen si un campo privado aparece en el catálogo público**.

---

## 9. Decisiones que necesito que tomes

1. ~~Color de acento~~ — **Decidido: naranja señal** (11 nov 2026). Ver §2.2.
2. **Existencias:** ¿mostrar número exacto («3 disponibles») o solo rango («Disponible / Últimas piezas»)? Recomiendo **rango**: protege información comercial y evita reclamos si se vende en mostrador al mismo tiempo.
3. **Precio por fórmula:** ¿publicar precios calculados por fórmula o solo precios fijos revisados? Recomiendo **solo precio fijo** al inicio; lo demás como «Cotizar».
4. **Entregas:** ¿solo recolección en tienda al inicio, o también entrega local? ¿Zonas y costo?
5. **Anticipo** para sobre pedido: ¿se mantiene el 50 % de REXORA?
6. **Fotografías:** ¿habrá fotografía propia? Las imágenes de catálogos externos no deben usarse sin permiso.
7. **Compatibilidad verificada:** ¿quién la captura y valida? Es el diferenciador principal y requiere trabajo continuo.
8. **Nombre y dominio:** ¿«REXORA» es el nombre comercial público? ¿Hay dominio?

# REXORA Web

Tienda en línea de refacciones conectada **en solo lectura** con REXORA.

## Iniciar

1. Doble clic en `INICIAR.cmd` (o `python app.py`). Abre http://127.0.0.1:8090
2. Para el panel interno, crea un usuario con `CREAR_INTERNO.cmd` y entra en http://127.0.0.1:8090/interno
3. Copia `config.example.json` como `config.json` y llena los datos del negocio (teléfono, WhatsApp, dirección, horario, transferencia).

No instala nada: usa Flask, waitress y Pillow que ya trae `C:\REXORA\.packages`.

## Qué lee de REXORA y qué no

- Solo lee estas columnas de `articles`: sku, número de parte, marca, marca de vehículo, tipo de pieza, aplicaciones, características, imágenes y precio de venta fijo.
- La existencia se calcula al momento (suma de saldos) y al cliente solo se le muestra «Disponible», «Últimas piezas» o «Sobre pedido».
- Nunca lee ni muestra proveedores, costos (`price_cents`), ubicaciones, recepciones ni movimientos.
- Las fotos pasan por `/img/...`: el cliente nunca ve de dónde vienen.
- La base de REXORA se abre con `mode=ro` y `query_only`: no puede escribir.

Pedidos, cotizaciones, cuentas, mensajes y compatibilidad verificada se guardan en `data/rexora_web.sqlite3`, separada de REXORA. Un pedido web **no** descuenta existencias: se registra en REXORA al cobrar o apartar.

## Precios

Por defecto solo se publica el precio de venta fijo (`sale_price_cents`). Las piezas sin precio fijo muestran «Solicitar cotización». Para publicar el precio calculado por fórmula, activa `precios.publicar_formula` en `config.json`.

## Pruebas

```
python tests\test_privacidad.py
```

Recorre todas las páginas y APIs públicas y falla si aparece cualquier dato interno.

## Cobros

No hay cobro en línea. Formas de pago: en tienda y transferencia (opcional, en `config.json`). Integrar una pasarela requiere definir antes proveedor, conciliación y controles de seguridad.

## Precios al momento con proveedores

Apagado por defecto. La web no escribe en la base de REXORA: entra a la API de REXORA como un usuario más y pide la consulta igual que el Buscador de Ventas (prioridad baja; las consultas de mostrador van primero).

1. En REXORA → Usuarios, crea un usuario para la tienda en línea con permiso **solo** en «Catálogos y tiendas».
2. En `config.json`, sección `consulta_proveedores`: `habilitada: true`, `url` de REXORA (por defecto `http://127.0.0.1:8088`), `usuario` y `contrasena`. Límites: `por_hora` (toda la web) y `por_cliente_hora` (por visitante).
3. Reinicia y revisa el estado en Panel interno → Precios al momento.

Al cliente solo le llega el precio final redondeado a pesos y «Disponible al siguiente día»; nunca proveedor, precio de compra ni existencia.

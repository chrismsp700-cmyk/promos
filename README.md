# Promos automáticas para AutoDocs (100% gratis)

Todo corre en GitHub Actions con la inferencia gratuita de GitHub Models: sin claves, sin tarjeta.

1. Crea un repositorio **público** en GitHub y sube estos archivos (respeta la carpeta `.github/workflows`).
2. Pestaña **Actions** → "Actualizar promos" → **Run workflow**. No hay que configurar ningún secreto.
3. Revisa el log: dice cuántas promos sacó de Copec, Shell y Aramco. Luego mira que `promos.json` tenga ofertas.
4. En AutoDocs → Combustible → Ofertas → Fuente en línea, pega:
   `https://raw.githubusercontent.com/TU_USUARIO/TU_REPO/main/promos.json`

Se actualiza solo todos los días. Si una página falla, conserva lo último bueno de esa cadena.
Si Settings → Actions → General → Workflow permissions está en "solo lectura", cámbialo a "Read and write".

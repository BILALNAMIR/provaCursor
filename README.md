# provaCursor

Buscador y extractor de equipos de futbol de la Federacio Catalana de Futbol (FCF).

## Que hace

El script:

1. Descubre los grupos de una competicion en la FCF.
2. Extrae los equipos de cada grupo desde las paginas de resultados.
3. Abre la ficha FCF de cada equipo y, si existe, la ficha del club.
4. Exporta contacto, localidad, provincia, web y otros campos a JSON y CSV.
5. Opcionalmente visita la web oficial de cada club para extraer emails, telefonos y redes.

## Instalacion

```bash
python3 -m pip install -r requirements.txt
```

## Uso rapido

Ejemplo para categorias autonomicas de Catalunya por debajo de Tercera Federacion:

```bash
python3 scripts/fcf_team_search.py \
  --scope catalunya-autonomicas-bajo-tercera \
  --output-json data/catalunya_autonomicas.json \
  --output-csv data/catalunya_autonomicas.csv \
  --verbose
```

Ejemplo solo con competiciones territoriales:

```bash
python3 scripts/fcf_team_search.py \
  --scope catalunya-territoriales \
  --output-json data/catalunya_territoriales.json \
  --output-csv data/catalunya_territoriales.csv
```

Ejemplo filtrando por provincia:

```bash
python3 scripts/fcf_team_search.py \
  --scope catalunya-territoriales \
  --province Girona \
  --output-json data/girona.json \
  --output-csv data/girona.csv
```

Ejemplo visitando la web oficial de cada club:

```bash
python3 scripts/fcf_team_search.py \
  --scope catalunya-territoriales \
  --crawl-official-sites \
  --max-pages-per-site 3 \
  --output-json data/webs_oficiales.json \
  --output-csv data/webs_oficiales.csv
```

Ejemplo exportando solo nombre, telefonos, web, email y ubicacion:

```bash
python3 scripts/fcf_team_search.py \
  --scope catalunya-territoriales \
  --field-preset contacto \
  --output-json data/contactos.json \
  --output-csv data/contactos.csv
```

O indicando manualmente las columnas:

```bash
python3 scripts/fcf_team_search.py \
  --scope catalunya-territoriales \
  --fields team_name resolved_phones resolved_website resolved_email resolved_location \
  --output-json data/contactos.json \
  --output-csv data/contactos.csv
```

## Opciones utiles

- `--season 2526`: temporada FCF.
- `--competitions primera-catalana segona-catalana`: lista manual de competiciones.
- `--province Barcelona`: filtra por provincia.
- `--city Igualada`: filtra por localidad.
- `--limit 20`: limita el numero final de equipos.
- `--field-preset contacto`: exporta un CSV compacto para contactos.
- `--fields ...`: selecciona exactamente las columnas de salida.
- `--crawl-official-sites`: visita tambien la web oficial encontrada en la ficha FCF.
- `--delay 0.5`: pausa entre peticiones.
- `--verbose`: muestra progreso por stderr.

## Salida

Se generan dos ficheros:

- JSON con una lista completa de equipos.
- CSV con los mismos campos en formato tabular.

Campos principales:

- `competition_name`
- `group`
- `team_name`
- `resolved_website`
- `resolved_email`
- `resolved_phones`
- `resolved_location`
- `resolved_city`
- `resolved_province`
- `fcf_team_url`
- `fcf_club_url`

Cuando se activa `--crawl-official-sites`, tambien se rellenan:

- `official_site_title`
- `official_site_description`
- `official_site_emails`
- `official_site_phones`
- `official_site_facebook`
- `official_site_instagram`
- `official_site_twitter`
- `official_site_youtube`

## Nota

La estructura de la FCF puede cambiar con el tiempo. Si alguna competicion cambia de URL o de formato HTML, conviene revisar el parser del script.

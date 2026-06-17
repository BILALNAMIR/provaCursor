#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://www.fcf.cat"
DEFAULT_TIMEOUT = 20
DEFAULT_SCOPE = "catalunya-autonomicas-bajo-tercera"
MAX_FETCH_RETRIES = 3
DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0.0.0 Safari/537.36 CursorFCFScraper/1.0"
    )
}

SCOPES = {
    "catalunya-autonomicas-bajo-tercera": [
        "lliga-elit",
        "primera-catalana",
        "segona-catalana",
        "tercera-catalana",
        "quarta-catalana",
    ],
    "catalunya-territoriales": [
        "primera-catalana",
        "segona-catalana",
        "tercera-catalana",
        "quarta-catalana",
    ],
}

FIELD_PRESETS = {
    "contacto": [
        "team_name",
        "resolved_phones",
        "resolved_website",
        "resolved_email",
        "resolved_location",
        "resolved_address",
        "resolved_city",
        "resolved_province",
    ]
}

FIELD_MAP = {
    "titular": "holder",
    "responsable": "contact_person",
    "domicili": "address",
    "localitat": "city",
    "provincia": "province",
    "codi postal": "postal_code",
    "telefons": "phones",
    "fax": "fax",
    "correu electronic": "email",
    "web": "website",
    "dia": "match_day",
    "horari": "match_time",
    "camp": "stadium",
}

SOCIAL_SITES = {
    "facebook": ("facebook.com",),
    "instagram": ("instagram.com",),
    "twitter": ("twitter.com", "x.com"),
    "youtube": ("youtube.com", "youtu.be"),
    "linkedin": ("linkedin.com",),
    "tiktok": ("tiktok.com",),
}

EMAIL_RE = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.I)
PHONE_RE = re.compile(
    r"(?:(?:\+34|0034)\s*)?(?:\d[\s().-]*){9,15}"
)
TEAM_LINK_RE = re.compile(r"/equip/(?P<season>\d+)/(?P<category>[^/]+)/(?P<slug>[^/?#]+)")
CLUB_LINK_RE = re.compile(r"/club/(?P<season>\d+)/(?P<slug>[^/?#]+)")
GROUP_LINK_RE = re.compile(
    r"/resultats/(?P<season>\d+)/futbol-11/(?P<competition>[^/]+)/(?P<group>grup-[^/?#]+)"
)
CONTACT_LINK_RE = re.compile(
    r"(contact|contacte|contacto|qui[-\s]?som|quienes[-\s]?somos|about)",
    re.I,
)


def clean_text(value: str | None) -> str:
    if not value:
        return ""
    return " ".join(value.replace("\xa0", " ").split())


def ascii_key(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    normalized = "".join(
        char for char in normalized if not unicodedata.combining(char)
    )
    normalized = normalized.replace(":", " ")
    normalized = re.sub(r"\s+", " ", normalized).strip().lower()
    return normalized


def infer_default_season() -> str:
    now = datetime.now(timezone.utc)
    start_year = now.year if now.month >= 7 else now.year - 1
    end_year = (start_year + 1) % 100
    return f"{start_year % 100:02d}{end_year:02d}"


def competition_title(slug: str) -> str:
    return slug.replace("-", " ").title()


def group_sort_key(group_slug: str) -> tuple[int, str]:
    match = re.search(r"(\d+)$", group_slug)
    if match:
        return (int(match.group(1)), group_slug)
    return (10**9, group_slug)


def first_non_empty(*values: str) -> str:
    for value in values:
        if clean_text(value):
            return clean_text(value)
    return ""


def unique_join(values: list[str], separator: str = " | ") -> str:
    output: list[str] = []
    seen: set[str] = set()
    for value in values:
        current = clean_text(value)
        if not current:
            continue
        if current not in seen:
            seen.add(current)
            output.append(current)
    return separator.join(output)


def build_location(*values: str) -> str:
    return unique_join(list(values), separator=", ")


def normalize_website(url: str) -> str:
    url = clean_text(url)
    if not url:
        return ""
    if url.startswith("//"):
        return f"https:{url}"
    if not re.match(r"^https?://", url, re.I):
        return f"https://{url}"
    return url


def normalize_phone_tokens(raw: str) -> list[str]:
    matches = PHONE_RE.findall(raw)
    normalized: list[str] = []
    seen: set[str] = set()
    for match in matches:
        token = clean_text(match)
        digits = re.sub(r"\D", "", token)
        if len(digits) < 9:
            continue
        if digits.startswith("34") and len(digits) == 11:
            token = f"+34 {digits[2:]}"
        elif digits.startswith("0034") and len(digits) == 13:
            token = f"+34 {digits[4:]}"
        elif token.startswith("+"):
            token = f"+{digits}"
        elif len(digits) == 9:
            token = digits
        else:
            token = digits
        if token not in seen:
            seen.add(token)
            normalized.append(token)
    return normalized


class FCFScraper:
    def __init__(self, timeout: int, delay: float, verbose: bool) -> None:
        self.timeout = timeout
        self.delay = delay
        self.verbose = verbose
        self.session = requests.Session()
        self.session.headers.update(DEFAULT_HEADERS)
        self.cache: dict[str, str] = {}

    def log(self, message: str) -> None:
        if self.verbose:
            print(message, file=sys.stderr)

    def fetch(self, url: str, allow_not_found: bool = False) -> str:
        if url in self.cache:
            return self.cache[url]
        last_error: Exception | None = None
        for attempt in range(1, MAX_FETCH_RETRIES + 1):
            try:
                response = self.session.get(url, timeout=self.timeout)
                if allow_not_found and response.status_code == 404:
                    return ""
                response.raise_for_status()
                html = response.text
                self.cache[url] = html
                if self.delay:
                    time.sleep(self.delay)
                return html
            except requests.RequestException as exc:
                last_error = exc
                if attempt >= MAX_FETCH_RETRIES:
                    break
                wait_seconds = attempt
                self.log(
                    f"[warn] Error al abrir {url} (intento {attempt}/{MAX_FETCH_RETRIES}): "
                    f"{exc}. Reintentando en {wait_seconds}s."
                )
                time.sleep(wait_seconds)
        if allow_not_found:
            return ""
        raise requests.RequestException(
            f"No se pudo abrir {url} tras {MAX_FETCH_RETRIES} intentos"
        ) from last_error

    def discover_groups(self, season: str, competition: str) -> list[str]:
        url = f"{BASE_URL}/resultats/{season}/futbol-11/{competition}/grup-1"
        html = self.fetch(url, allow_not_found=True)
        if not html:
            return []
        soup = BeautifulSoup(html, "html.parser")
        groups = {"grup-1"}
        for anchor in soup.select("a[href]"):
            href = anchor.get("href", "")
            match = GROUP_LINK_RE.search(href)
            if not match:
                continue
            if match.group("competition") != competition:
                continue
            groups.add(match.group("group"))
        return sorted(groups, key=group_sort_key)

    def extract_group_team_links(
        self, season: str, competition: str, group_slug: str
    ) -> list[dict[str, str]]:
        url = f"{BASE_URL}/resultats/{season}/futbol-11/{competition}/{group_slug}"
        html = self.fetch(url, allow_not_found=True)
        if not html:
            return []
        soup = BeautifulSoup(html, "html.parser")
        teams: dict[str, dict[str, str]] = {}
        for anchor in soup.select("a[href]"):
            href = urljoin(BASE_URL, anchor.get("href", ""))
            match = TEAM_LINK_RE.search(href)
            if not match or match.group("season") != season:
                continue
            name = clean_text(anchor.get_text(" ", strip=True))
            if not name:
                name = match.group("slug").replace("-", " ").upper()
            teams[href] = {
                "team_name": name,
                "team_slug": match.group("slug"),
                "team_url": href,
                "team_category_slug": match.group("category"),
            }
        return list(teams.values())

    def parse_table_fields(self, soup: BeautifulSoup) -> tuple[dict[str, str], dict[str, str]]:
        fields: dict[str, str] = {}
        links: dict[str, str] = {}
        for td in soup.select("td"):
            label_node = td.find("span", class_=lambda value: value and "apexbold" in value)
            if not label_node:
                continue
            label_original = clean_text(label_node.get_text(" ", strip=True)).rstrip(":")
            if not label_original:
                continue
            label = ascii_key(label_original)
            full_text = clean_text(td.get_text(" ", strip=True))
            value = full_text
            if full_text.lower().startswith(label_original.lower()):
                value = clean_text(full_text[len(label_original) :].lstrip(": "))
            else:
                value = clean_text(full_text.replace(label_original, "", 1).lstrip(": "))
            fields[label] = value
            for anchor in td.select("a[href]"):
                href = clean_text(anchor.get("href", ""))
                if not href:
                    continue
                if href.startswith("mailto:"):
                    links["correu electronic"] = href.replace("mailto:", "", 1)
                elif href.startswith("tel:"):
                    links["telefons"] = href.replace("tel:", "", 1)
                elif not href.startswith("javascript:"):
                    links[label] = href
        return fields, links

    def normalized_contact_fields(
        self, raw_fields: dict[str, str], raw_links: dict[str, str]
    ) -> dict[str, str]:
        normalized: dict[str, str] = {}
        for source_key, target_key in FIELD_MAP.items():
            value = raw_fields.get(source_key, "")
            if source_key == "telefons":
                phone_values = normalize_phone_tokens(
                    unique_join([raw_links.get(source_key, ""), value], separator=", ")
                )
                normalized[target_key] = unique_join(phone_values, separator=", ")
            elif source_key == "correu electronic":
                email = first_non_empty(raw_links.get(source_key, ""), value)
                normalized[target_key] = clean_text(email)
            elif source_key == "web":
                website = first_non_empty(raw_links.get(source_key, ""), value)
                normalized[target_key] = normalize_website(website)
            else:
                normalized[target_key] = clean_text(value)
        return normalized

    def parse_entity_page(self, url: str) -> dict[str, Any]:
        html = self.fetch(url)
        soup = BeautifulSoup(html, "html.parser")
        raw_fields, raw_links = self.parse_table_fields(soup)
        normalized = self.normalized_contact_fields(raw_fields, raw_links)
        title = ""
        og_title = soup.find("meta", attrs={"property": "og:title"})
        if og_title and og_title.get("content"):
            title = clean_text(og_title["content"])
        elif soup.title and soup.title.string:
            title = clean_text(soup.title.string)
        title = title.removeprefix("FCF | ").strip()

        club_url = ""
        for anchor in soup.select("a[href]"):
            href = urljoin(BASE_URL, anchor.get("href", ""))
            if CLUB_LINK_RE.search(href):
                club_url = href
                break

        return {
            "title": title,
            "url": url,
            "club_url": club_url,
            "raw_fields": raw_fields,
            "normalized_fields": normalized,
        }

    def crawl_official_site(self, site_url: str, max_pages: int) -> dict[str, str]:
        home_url = normalize_website(site_url)
        if not home_url:
            return {}

        homepage_host = urlparse(home_url).netloc.lower().removeprefix("www.")
        pending = [home_url]
        visited: set[str] = set()
        emails: set[str] = set()
        phones: set[str] = set()
        social_links: dict[str, str] = {}
        title = ""
        description = ""

        while pending and len(visited) < max_pages:
            current_url = pending.pop(0)
            if current_url in visited:
                continue
            visited.add(current_url)
            try:
                response = self.session.get(current_url, timeout=self.timeout)
                response.raise_for_status()
            except requests.RequestException as exc:
                self.log(f"[warn] No se pudo abrir {current_url}: {exc}")
                continue

            content_type = response.headers.get("content-type", "")
            if "html" not in content_type:
                continue

            html = response.text
            soup = BeautifulSoup(html, "html.parser")

            if not title and soup.title and soup.title.string:
                title = clean_text(soup.title.string)

            if not description:
                meta = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
                if not meta:
                    meta = soup.find("meta", attrs={"property": "og:description"})
                if meta and meta.get("content"):
                    description = clean_text(meta["content"])

            page_text = soup.get_text(" ", strip=True)

            for email in EMAIL_RE.findall(html):
                emails.add(email.lower())

            for anchor in soup.select("a[href^='mailto:']"):
                emails.add(anchor["href"].replace("mailto:", "", 1).strip().lower())

            for phone in normalize_phone_tokens(page_text):
                phones.add(phone)

            for anchor in soup.select("a[href^='tel:']"):
                for phone in normalize_phone_tokens(anchor["href"]):
                    phones.add(phone)

            for anchor in soup.select("a[href]"):
                href = urljoin(response.url, anchor.get("href", ""))
                if not href:
                    continue
                host = urlparse(href).netloc.lower()
                host_no_www = host.removeprefix("www.")
                for social_name, host_variants in SOCIAL_SITES.items():
                    if host_no_www in host_variants and social_name not in social_links:
                        social_links[social_name] = href

                if len(visited) + len(pending) >= max_pages:
                    continue
                same_domain = host_no_www == homepage_host
                anchor_text = clean_text(anchor.get_text(" ", strip=True))
                if same_domain and CONTACT_LINK_RE.search(f"{href} {anchor_text}"):
                    normalized_href = href.split("#", 1)[0]
                    if normalized_href not in visited and normalized_href not in pending:
                        pending.append(normalized_href)

        result = {
            "official_site": home_url,
            "official_site_title": title,
            "official_site_description": description,
            "official_site_emails": unique_join(sorted(emails), separator=", "),
            "official_site_phones": unique_join(sorted(phones), separator=", "),
            "official_site_pages_visited": str(len(visited)),
        }
        for social_name in SOCIAL_SITES:
            result[f"official_site_{social_name}"] = social_links.get(social_name, "")
        return result


def flatten_raw_fields(raw_fields: dict[str, str]) -> str:
    return json.dumps(raw_fields, ensure_ascii=True, sort_keys=True)


def build_row(
    competition: str,
    group_slug: str,
    team_seed: dict[str, str],
    team_data: dict[str, Any],
    club_data: dict[str, Any] | None,
    site_data: dict[str, str] | None,
) -> dict[str, str]:
    team_fields = team_data["normalized_fields"]
    club_fields = club_data["normalized_fields"] if club_data else {}
    row = {
        "competition_slug": competition,
        "competition_name": competition_title(competition),
        "group": group_slug,
        "team_name": first_non_empty(team_data["title"], team_seed["team_name"]),
        "team_slug": team_seed["team_slug"],
        "fcf_team_url": team_seed["team_url"],
        "fcf_club_name": club_data["title"] if club_data else "",
        "fcf_club_url": club_data["url"] if club_data else "",
        "team_contact_person": team_fields.get("contact_person", ""),
        "team_holder": team_fields.get("holder", ""),
        "team_address": team_fields.get("address", ""),
        "team_city": team_fields.get("city", ""),
        "team_province": team_fields.get("province", ""),
        "team_postal_code": team_fields.get("postal_code", ""),
        "team_phones": team_fields.get("phones", ""),
        "team_email": team_fields.get("email", ""),
        "team_website": team_fields.get("website", ""),
        "team_match_day": team_fields.get("match_day", ""),
        "team_match_time": team_fields.get("match_time", ""),
        "team_stadium": team_fields.get("stadium", ""),
        "club_contact_person": club_fields.get("contact_person", ""),
        "club_address": club_fields.get("address", ""),
        "club_city": club_fields.get("city", ""),
        "club_province": club_fields.get("province", ""),
        "club_postal_code": club_fields.get("postal_code", ""),
        "club_phones": club_fields.get("phones", ""),
        "club_email": club_fields.get("email", ""),
        "club_website": club_fields.get("website", ""),
        "resolved_website": first_non_empty(
            club_fields.get("website", ""),
            team_fields.get("website", ""),
        ),
        "resolved_email": first_non_empty(
            club_fields.get("email", ""),
            team_fields.get("email", ""),
        ),
        "resolved_phones": unique_join(
            [club_fields.get("phones", ""), team_fields.get("phones", "")],
            separator=", ",
        ),
        "resolved_address": first_non_empty(
            club_fields.get("address", ""),
            team_fields.get("address", ""),
        ),
        "resolved_city": first_non_empty(
            club_fields.get("city", ""),
            team_fields.get("city", ""),
        ),
        "resolved_province": first_non_empty(
            club_fields.get("province", ""),
            team_fields.get("province", ""),
        ),
        "team_raw_fields": flatten_raw_fields(team_data["raw_fields"]),
        "club_raw_fields": flatten_raw_fields(club_data["raw_fields"]) if club_data else "",
    }
    row["resolved_location"] = build_location(
        row["resolved_address"],
        row["resolved_city"],
        row["resolved_province"],
    )
    if site_data:
        row.update(site_data)
    return row


def project_rows(rows: list[dict[str, str]], selected_fields: list[str] | None) -> list[dict[str, str]]:
    if not selected_fields:
        return rows
    projected: list[dict[str, str]] = []
    for row in rows:
        projected.append({field: row.get(field, "") for field in selected_fields})
    return projected


def write_json(output_path: Path, rows: list[dict[str, str]]) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(rows, indent=2, ensure_ascii=True),
        encoding="utf-8",
    )


def write_csv(
    output_path: Path,
    rows: list[dict[str, str]],
    selected_fields: list[str] | None = None,
) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames: list[str] = list(selected_fields or [])
    if not fieldnames:
        for row in rows:
            for key in row:
                if key not in fieldnames:
                    fieldnames.append(key)

    with output_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Busca equipos en la FCF, extrae su ficha y opcionalmente visita "
            "la web oficial de cada club."
        )
    )
    parser.add_argument(
        "--season",
        default=infer_default_season(),
        help="Codigo de temporada FCF, por ejemplo 2526.",
    )
    parser.add_argument(
        "--scope",
        default=DEFAULT_SCOPE,
        choices=sorted(SCOPES),
        help="Conjunto predefinido de competiciones.",
    )
    parser.add_argument(
        "--competitions",
        nargs="+",
        help=(
            "Lista manual de competiciones FCF. "
            "Ejemplos: primera-catalana segona-catalana"
        ),
    )
    parser.add_argument(
        "--province",
        help="Filtra por provincia usando el valor de la ficha FCF.",
    )
    parser.add_argument(
        "--city",
        help="Filtra por localidad usando el valor de la ficha FCF.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        help="Limita el numero final de equipos exportados.",
    )
    parser.add_argument(
        "--output-json",
        default="data/fcf_teams.json",
        help="Ruta del JSON de salida.",
    )
    parser.add_argument(
        "--output-csv",
        default="data/fcf_teams.csv",
        help="Ruta del CSV de salida.",
    )
    parser.add_argument(
        "--fields",
        nargs="+",
        help=(
            "Lista de columnas a exportar. "
            "Ejemplo: --fields team_name resolved_phones resolved_website "
            "resolved_email resolved_location"
        ),
    )
    parser.add_argument(
        "--field-preset",
        choices=sorted(FIELD_PRESETS),
        help="Preset de columnas. Usa 'contacto' para un CSV compacto.",
    )
    parser.add_argument(
        "--crawl-official-sites",
        action="store_true",
        help="Si se activa, visita la web oficial de cada club/equipo.",
    )
    parser.add_argument(
        "--max-pages-per-site",
        type=int,
        default=3,
        help="Numero maximo de paginas a visitar por web oficial.",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.0,
        help="Pausa opcional entre peticiones FCF.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT,
        help="Timeout por peticion en segundos.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Muestra progreso por stderr.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    competitions = args.competitions or SCOPES[args.scope]
    province_filter = ascii_key(args.province) if args.province else ""
    city_filter = ascii_key(args.city) if args.city else ""
    selected_fields = args.fields or (
        list(FIELD_PRESETS[args.field_preset]) if args.field_preset else None
    )

    scraper = FCFScraper(timeout=args.timeout, delay=args.delay, verbose=args.verbose)
    rows: list[dict[str, str]] = []

    for competition in competitions:
        scraper.log(f"[info] Descubriendo grupos de {competition}")
        try:
            groups = scraper.discover_groups(args.season, competition)
        except requests.RequestException as exc:
            scraper.log(f"[warn] No se pudo leer la competicion {competition}: {exc}")
            continue
        if not groups:
            scraper.log(f"[warn] No se encontraron grupos para {competition}")
            continue

        for group_slug in groups:
            scraper.log(f"[info] Leyendo {competition} {group_slug}")
            try:
                teams = scraper.extract_group_team_links(args.season, competition, group_slug)
            except requests.RequestException as exc:
                scraper.log(f"[warn] No se pudo leer {competition} {group_slug}: {exc}")
                continue
            for team_seed in teams:
                scraper.log(f"[info] Ficha equipo: {team_seed['team_name']}")
                try:
                    team_data = scraper.parse_entity_page(team_seed["team_url"])
                except requests.RequestException as exc:
                    scraper.log(
                        f"[warn] No se pudo abrir la ficha del equipo "
                        f"{team_seed['team_url']}: {exc}"
                    )
                    continue
                club_data = None
                club_url = clean_text(team_data.get("club_url", ""))
                if club_url:
                    try:
                        club_data = scraper.parse_entity_page(club_url)
                    except requests.RequestException as exc:
                        scraper.log(f"[warn] No se pudo abrir la ficha de club {club_url}: {exc}")

                site_url = first_non_empty(
                    (club_data or {}).get("normalized_fields", {}).get("website", ""),
                    team_data["normalized_fields"].get("website", ""),
                )
                site_data = {}
                if args.crawl_official_sites and site_url:
                    site_data = scraper.crawl_official_site(site_url, args.max_pages_per_site)

                row = build_row(
                    competition=competition,
                    group_slug=group_slug,
                    team_seed=team_seed,
                    team_data=team_data,
                    club_data=club_data,
                    site_data=site_data,
                )

                if province_filter:
                    resolved_province = ascii_key(row.get("resolved_province", ""))
                    if resolved_province != province_filter:
                        continue

                if city_filter:
                    resolved_city = ascii_key(row.get("resolved_city", ""))
                    if resolved_city != city_filter:
                        continue

                rows.append(row)
                if args.limit and len(rows) >= args.limit:
                    break
            if args.limit and len(rows) >= args.limit:
                break
        if args.limit and len(rows) >= args.limit:
            break

    json_path = Path(args.output_json)
    csv_path = Path(args.output_csv)
    export_rows = project_rows(rows, selected_fields)
    write_json(json_path, export_rows)
    write_csv(csv_path, export_rows, selected_fields=selected_fields)

    print(
        json.dumps(
            {
                "teams": len(rows),
                "season": args.season,
                "competitions": competitions,
                "fields": selected_fields,
                "json": str(json_path),
                "csv": str(csv_path),
                "crawl_official_sites": args.crawl_official_sites,
            },
            ensure_ascii=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

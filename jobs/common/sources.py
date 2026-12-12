SOURCES = {"oikotie", "vuokraovi", "sato","lumo","inna","kodisto"}

def check_source(source: str) -> str:
    if source not in SOURCES:
        raise ValueError(f"unknown source {source}, expected one of {sorted(SOURCES)}")
    return source
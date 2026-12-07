# Enea Scraper dla Home Assistant

Integracja pobiera godzinowe zużycie i oddanie energii z eBOK Enea. Aktualizacja
odbywa się przy uruchomieniu oraz co 24 godziny, za dni do wczoraj włącznie,
według czasu w Polsce. Jeśli Enea nie udostępniła jeszcze danych lub wystąpił
błąd, integracja ponowi próbę przy kolejnej aktualizacji. Nie zapisuje zerowych
pomiarów zastępujących brak danych. Można również wymusić odświeżenie w opcjach.

## Import historii

W opcjach integracji wybierz **Import Historical Data** i podaj datę początkową
w formacie `YYYY-MM-DD`, nie późniejszą niż początek danych na koncie. Domyślna
data `2019-12-20` pochodzi z oryginalnego skryptu pobierania i można ją zmienić.
Import może trwać długo: portal jest odpytywany osobno o każdy dzień.

**Przed importem wykonaj kopię bazy recorder.** Import przelicza i nadpisuje
istniejące godzinowe statystyki obu liczników Enea w pobranym zakresie, usuwając
skoki i uzupełniając luki w tym zakresie. Nie usuwa statystyk innych encji.
Jeśli import obejmuje całą dotychczasową historię licznika, ostatnia istniejąca
suma pozostaje punktem odniesienia, a poprzednie są przeliczane wstecz. Kolejne
dzienne importy kontynuują ostatnią sumę. Wcześniejsze sumy mogą być ujemne,
ponieważ są to wartości umowne, a zużycie wylicza się z różnic między nimi.

Jeżeli wcześniejsze statystyki są poza zakresem importu, zakres musi zaczynać
się godzinę po ostatniej z nich. Import zostaje odrzucony, jeśli istnieją nowsze
statystyki poza pobranym zakresem albo w pobranych danych brakuje godzin lub
całych dni. Sprawdź dane w eBOK, wybierz wcześniejszą datę i ponów import.
Oba liczniki są sprawdzane przed zapisem, ale zapisy w recorderze odbywają się
osobno; w razie awarii w trakcie zapisu jeden mógł zostać zaimportowany.

Testy niezależne od Home Assistant: `python3 -m unittest discover -s tests -v`.

# Enea Scraper dla Home Assistant

Integracja pobiera godzinowe zużycie i oddanie energii z eBOK Enea. Aktualizacja
odbywa się przy uruchomieniu oraz co 24 godziny, za dni do wczoraj włącznie,
według czasu w Polsce. Jeśli Enea nie udostępniła jeszcze danych lub wystąpił
błąd, integracja ponowi próbę przy kolejnej aktualizacji. Nie zapisuje zerowych
pomiarów zastępujących brak danych. Można również wymusić odświeżenie w opcjach.

## Logowanie

Enea przeniosła logowanie do Moja Enea i stosuje reCAPTCHA oraz czasem SMS.
Integracja nie loguje się już hasłem. Aby ją połączyć, zaloguj się w prywatnym
oknie przeglądarki do `ebok.enea.pl`, otwórz stronę eBOK, np. historię faktur,
otwórz narzędzia deweloperskie i zakładkę Network/Sieć, odśwież stronę, wybierz
żądanie tej strony i użyj **Copy as cURL**. Wklej wynik wyłącznie w formularzu
integracji Home Assistant. Zamknij prywatne okno bez wylogowania.

Skopiowany tekst i zapisane przez integrację ciasteczka dają dostęp do konta:
traktuj je jak hasło i nikomu nie wysyłaj. Integracja podtrzymuje sesję eBOK
co 10 minut. Enea może jednak zakończyć ją niezależnie od aktywności; wtedy HA
poprosi o ponowne uwierzytelnienie. Rozwiązanie bazuje na działaniu Enei,
nie na oficjalnym API; jego trwałość nie jest gwarantowana.

## Import historii

W opcjach integracji wybierz **Import Historical Data** i podaj datę początkową
w formacie `YYYY-MM-DD`, nie późniejszą niż początek danych na koncie. Domyślna
data `2019-12-20` pochodzi z oryginalnego skryptu pobierania i można ją zmienić.
Import może trwać długo: portal jest odpytywany osobno o każdy dzień.
Import jest wykonywany od najstarszego dostępnego dnia do najnowszego. Okno
pokazuje postęp, a po każdym dniu statystyki są zapisywane. Jeżeli import
zostanie przerwany, uruchom go ponownie z tą samą datą: wznowi od kolejnego
zapisanego dnia. Po zakończeniu pojawi się komunikat o sukcesie albo błędzie.
Jeśli Enea zamiast wybranej starszej daty zwraca pierwszy dostępny dzień,
integracja przeskakuje do tego dnia i pobiera go ponownie tylko raz.

**Przed importem wykonaj kopię bazy recorder.** Import przelicza i nadpisuje
istniejące godzinowe statystyki obu liczników Enea w pobranym zakresie, usuwając
skoki i uzupełniając luki w tym zakresie. Nie usuwa statystyk innych encji.
Jeśli import obejmuje całą dotychczasową historię licznika, ostatnia istniejąca
suma pozostaje punktem odniesienia, a poprzednie są przeliczane wstecz. Kolejne
dzienne importy kontynuują ostatnią sumę. Wcześniejsze sumy mogą być ujemne,
ponieważ są to wartości umowne, a zużycie wylicza się z różnic między nimi.

Istniejące nowsze sumy są w razie potrzeby przesuwane o stałą wartość, aby
zachować ciągłość; różnice między nimi pozostają niezmienione. Brakujące
pomiary nie są zastępowane zerami, a import przechodzi do następnego dnia.
Opóźnione dane można następnie pobrać w kolejnej aktualizacji.
Oba liczniki są sprawdzane przed zapisem, ale zapisy w recorderze odbywają się
osobno; w razie awarii w trakcie zapisu jeden mógł zostać zaimportowany.

Testy niezależne od Home Assistant: `python3 -m unittest discover -s tests -v`.

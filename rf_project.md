# Projekt: nadajnik i odbiornik 6 GHz w TSMC 40 nm

Materiał do przedstawienia zespołom na spotkaniu otwierającym. Dalej:
specyfikacja i arkusz budżetu w [PROJEKT_SPEC_SYSTEM.md](PROJEKT_SPEC_SYSTEM.md),
szablony do wypełnienia w [PROJEKT_KARTY.md](PROJEKT_KARTY.md).

---

## 1. Temat

Projektujecie uproszczony **tor nadawczo-odbiorczy (TRX) dla Wi-Fi w paśmie
6 GHz** w technologii TSMC 40 nm: od wejścia antenowego odbiornika (RX) do
wyjścia antenowego nadajnika (TX). Tor pracuje naprzemiennie (time division
duplex, TDD) więc odbiornik i nadajnik nie muszą działać jednocześnie, ale
**dzielą jedno źródło sygnału LO**.

Każdy z trzech zespołów projektuje **ten sam tor według tej samej specyfikacji
ramowej**. Na ostatnim spotkaniu prezentujemy i porównujemy wyniki. Przy jednakowej
specyfikacji różnice w uzyskanych parametrach powinny mieć swoje źródło głównie
w decyzjach projektowych podjętych przez poszczególne zespoły.

**Wszystkie bloki tego toru projektowałeś(-aś) już na laboratorium.** Projekt
dokłada do nich warstwe **systemową**: twój blok musi współpracować z blokami
pozostałych członków zespołu i mieścić się we wspólnym budżecie.

## 2. Tor i jego działanie

### Odbiornik

```
   (50 Ω)      ┌─────┐     ┌─────┐     ┌─────┐     ┌ ─ ─ ┐
   PORT ──────▶│ LNA │────▶│ MIX │────▶│ VGA │────▶  LPF  ──▶ wyjście BB
   antena      └─────┘     └──▲──┘     └─────┘     └ ─ ─ ┘
                              │
                            ┌────┐
                            │ LO │
                            └────┘
```

- **LNA** wzmacnia sygnał odebrany z anteny — słaby, bo po drodze od nadajnika
  ubyło z niego kilkadziesiąt dB. Pracuje na wejściu, więc to on **decyduje
  o współczynniku szumu całego toru** (wzór Friisa). Należy uwzględnić, że jego
  wejście będzie podłączone do interfejsu 50 Ω (antena, filtr).
- **MIX** przenosi sygnał z 6 GHz do pasma podstawowego (BB) — konwersja w dół.
  LO ma tę samą częstotliwość co sygnał — **bezpośrednia konwersja**. Na wyjściu
  dostajesz sygnał o częstotliwości równej odstrojeniu wejścia od LO (np. ton
  6,001 GHz przy LO 6,000 GHz daje 1 MHz).
- **VGA**, czyli wzmacniacz o regulowanym wzmocnieniu, dopasowuje poziom
  sygnału do wymagań bloku wejściowego toru BB (najczęściej przetwornika A/C).
  Projektowany RX ma obsłużyć zarówno sygnał na granicy czułości (−82 dBm), jak
  i sygnał stosunkowo silny (−30 dBm), czyli **ponad 50 dB zakresu dynamicznego**.
  Przy stałym wzmocnieniu toru RX albo słaby sygnał RF ginąłby w szumie, albo mocny
  sygnał zbyt szybko powodowałby kompresję. Zakres regulacji można podzielić między
  VGA a przełączane wzmocnienie LNA (o ile zespół na taki wariant się zdecyduje).
- **LPF** jeśli na wyjściu mieszacza obecny jest silny przesłuch LO lub prążek
  w częstotlliwości lustrzanej, należy je odfiltrować, aby do BB trafiał jedynie
  sygnał użyteczny. Zwróć uwagę na poprawny dobór częstotliwości granicznej.
- **Wyjście BB** należy zamodelować obciążenie, które w prawdziwym odbiorniku
  wprowadziłby przetwornik A/C.

### Nadajnik

```
            ┌─────┐     ┌ ─ ─ ┐     ┌────────┐     ┌────┐
   BB ─────▶│ MIX │────▶  BPF  ────▶│ driver │────▶│ PA │──▶ (50 Ω) antena
            └──▲──┘     └ ─ ─ ┘     └────────┘     └────┘
               │
             ┌────┐
             │ LO │
             └────┘
                        .
```

- **MIX** podnosi sygnał z pasma podstawowego do 6 GHz.
- **BPF** jeśli na wyjściu mieszacza obecny jest silny przesłuch LO lub prążek
  w częstotlliwości lustrzanej, należy je odfiltrować, aby do RF trafiał jedynie
  sygnał użyteczny.
- **Driver** (przedwzmacniacz) jest wymagany, ponieważ wzmacniacz mocy posiada
  szerokie tranzystory, a zatem wykazuje dużą pojemność wejściową, której sam
  mieszacz nie jest w stanie dostatecznie szybko przeładować.
- **PA** dostarcza do anteny 50 Ω sygnał o mocu **+16 dBm**, pracując z zapasem
 liniowości (ang. back off, BO), ponieważ sygnał Wi-Fi ma dużą wartość szczytową
 względem średniej (PAPR).

### Uwaga
- **Jeden mieszacz nie wystarczy do pełnej modulacji.** W nadajniku mieszacz
  pobudzony rzeczywistym sygnałem z pasma podstawowego daje **dwa prążki**:
  na $f_\mathrm{LO} + f_\mathrm{BB}$ i na $f_\mathrm{LO} - f_\mathrm{BB}$.
  Jeden z nich jest oczekiwany, drugi to zmarnowana moc i zajęte pasmo.
  Nieporządany produkt można w tym przypadku odfiltrować. W odbiorniku efekt
  jest analogiczny, choć z gorszymi konsekwencjami - sygnały leżące w jednakowej
  odległości ∆f **po obu stronach LO** trafiają po konwersji na tę samą
  częstotliwość w BB i nie da się ich już rozdzielić. Efekt ten znika, gdy
  jeśli zastosuje się mieszacze kwadraturowe (dwa mieszacze pracujące z LO
  przesuniętym o 90° — gałęzie I i Q: niepotrzebna wstęga kasuje się w
  sumowaniu). Przy uproszczonych pomiarach jednym bądź dwoma tonami efekty te
  nie przeszkadzają (dlatego gałąź Q jest zadaniem *stretch) ale w rzeczywistym
  urządzeniu uniemożliwiłyby poprawną modulację/demodulację sygnału.
- Przy bezpośredniej konwersji produkty intermodulacji potrafią wypaść **na
  zerowej częstotliwości**. Dlatego rozstaw tonów do pomiaru IP3 nie jest
  dowolny — dobierzcie go i uzasadnijcie.

## 3. Specyfikacja

**Dane** (pełna lista z uzasadnieniem i źródłami: [PROJEKT_SPEC_SYSTEM.md](PROJEKT_SPEC_SYSTEM.md)):

| Parametr | Wartość |
|---|---|
| Technologia | TSMC 40 nm, biblioteka `tsmcN40`, Cadence + SpectreRF |
| Częstotliwość pracy | 6 GHz, kanał 20 MHz |
| Architektura | bezpośrednia konwersja\*, jeden LO dla RX i TX |
| Zasilanie | 1,1 V (LNA, mieszacze, LO), 2 V (PA)\*\* |
| Wejście RX i wyjście TX | 50 Ω |
| Współczynnik szumu toru RX | < 10 dB |
| Zakres sygnałów na wejściu RX | od −82 dBm (czułość) do −30 dBm |
| Moc wyjściowa TX | +16 dBm do 50 Ω, z zapasem 8 dB od punktu kompresji |
| Sygnał testowy | jeden ton (wzmocnienie, szum), dwa tony (IP3), QPSK/QAM\*\*\* |
| Elementy i polaryzacja | rzeczywiste z `tsmcN40`, biasowanie wewnątrz bloku — punkt 4 |

\* możliwa zmiana architektury po uzgodnieniu z prowadzącym
\*\* zasilanie PA można modyfikować, mając na uwadze stres napięciowy tramzystorów
\*\*\* test sygnałem zmodulowanym wymagany jest dla LNA i PA we wszystkich zespołach, a dla całego toru w zespołach, które wybiorą wariant *stretch*

**Do ustalenia przez zespół** w trakcie pierwszych spotkań:

1. **Budżet toru.** Rozdzielenie szumu i liniowości na bloki: jakie wzmocnienie,
   jaki NF i jaki IIP3 ma mieć LNA, a jakie mieszacz i VGA, żeby tor zmieścił się
   w 10 dB i w −30 dBm na wejściu.
2. **Specyfikacja interfejsów.** Dla każdego połączenia między blokami:
   amplituda sygnału, poziom składowej stałej, impedancja, pojemność obciążenia,
   sygnał różnicowy czy niesymetryczny, sprzężenie AC czy DC. Kto łamie ustalenia,
   bez informacji, psuje pracę koleżanki/kolegi z zespołu.
3. **Amplituda i dystrybucja LO** oraz poziom sygnału w pasmie podstawowym
   na wejściu nadajnika.
4. **Regulacja wzmocnienia** — ile dB relizowane w VGA, a ile przez przełączane
   wzmocnienie LNA (jeśli implementowane), jaki jest krok i czym jest sterowany.
5. **Budżet mocowy** — ile miliwatów przypada na dany blok.
6. **Poziomy i rozstaw tonów** w pomiarach.

Powyższe ustalenia wraz z motywacją i obliczeniami należy zapisać w karcie projektu.
Od tego momentu stają się one obowiązujące. Zmiana jest możliwa przez integratora i
z wiedzą wszystkich członków zespołu.

## 4. Elementy biblioteczne w projekcie

- **Wszystkie elementy bloków rzeczywiste, z biblioteki technologicznej.** Tranzystory,
  cewki, kondensatory i rezystory z `tsmcN40` (nie z `analogLib`).
- **Jedyny wyjątek: transformatory i symetryzatory (baluny).** W bibliotece technologicznej
  ich nie ma. Można je zamodelować (jak w lab 4), lub wykorzystać dostępne komponenty idealne
  **z uwzględnieniem realnej dobroci** Przydatne komponenty z `analogLib`:
  - ideal balun - idealny symetryzator dwukierunkowy (uwaga: symetryzuje również DC)
  - mind (sprzężenie między cewkami, -1..1)
  - xfmr (transformator)
  - indq (cewka z dobrocią, alternatywa: lub ind z uwzględnieniem pola Resistance)
  - capq (kondensator z dobrocią)

- **Każdy blok ma własne, wewnętrzne biasowanie.** Blok ma mieć w sobie obwód polaryzacji.
  Na zewnątrz bloku wyprowadzone tylko: zasilania, sygnały, i — jeśli tak ustali zespół —
  wspólna referencja prądowa oraz cyfrowe sygnały sterujące (np. kroki wzmocnienia VGA).
- **Bloki zastępcze są jako szkielet.** Idealne bloki w torze pozwalają uruchomić całość
  od pierwszego tygodnia. W czasie realizacji projektu powinny być podmieniane na rzeczywiste
  zaprojektowane układy. W oddawanym torze nie pownno być bloków zastępczych.

## 5. Zespoły i role

Trzy zespoły: **8, 8 i 7 osób**. W każdym:

| Rola | Zadanie |
|---|---|
| **Integrator systemowy** | top-level testbench, budżet toru, specyfikacja interfejsów, scalanie bloków |
| **Projektant LNA** | wzmacniacz niskoszumny |
| **Projektant DNC MIX** | mieszacz obniżający częstotliwość |
| **Projektant VGA** | wzmacniacz o regulowanym wzmocnieniu w pasmie podstawowym |
| **Projektant LO** | oscylator i bufor |
| **Projektant UPC MIX** | mieszacz podwyższający częstotliwość |
| **Projektant drivera** | przedwzmacniacz PA |
| **Projektant PA** | wzmacniacz mocy |

Integrator nie projektuje na poziomie tranzystorów, ale widzi cały tor i kontroluje budżet.

Za projekt **LPF**/**BPF** - jeśli jest wymagany - domyślnie odpowiada projektant
**DNC MIX**/**UPC MIX** chyba że zespół ustali inaczej.

### Lider

**Liderem** — jest jedna z osób z powyższej tabeli, projektant albo integrator,
wybrana przez zespół na pierwszym spotkaniu. Poza swoim blokiem odpowiada za
koordynację i prezentację zespołową.

Żeby to nie było samo obciążenie, rola ma trzy przeciwwagi:

- **Lider ma prawo wyboru bloku najmniej ryzykownego**
- Integrator oddaje testbench i budżet; **lider oddaje kartę projektu, rejestr
  decyzji i zmian oraz prezentację końcową**. Rejestr jest istotnym dokumentem,
  ponieważ sporo kłopotów w takim torze bierze się z niezgłoszonej zmiany w
  interfejsie, a rejestr mówi, kto, kiedy i co zmienił oraz kogo to dotyczy.

**Dla chętnych, po uzgodnieniu z prowadzącym**, blok może być rozszerzony:
np. zamiast samego VCO z buforem — **pętla PLL** z dzielnikiem i detektorem fazy.
Oscylator na 12 GHz z lab2 plus dzielnik przez 2 daje 6 GHz, a przy okazji
**kwadraturę**, czyli gotowe LO dla gałęzi I i Q.

## 6. Top-level testbench

**Zbudowanie toru i jego testbencha jest częścią projektu** i odpowiada za nie integrator.

Co taki testbench musi zawierać:

- hierarchiczną komórkę całego toru, w której **każdy blok da się przełączyć
  między wersją zastępczą a własnym projektem** — dzięki temu tor działa od
  początku projektu, a bloki są podmieniane po kolei;
- bloki zastępcze: elementy idealne, które realizują funkcję bloków rzeczywistych;
- zestaw analiz całego toru: `sp` (dopasowanie), `hb` z jednym tonem
  i z dwoma (wzmocnienie, kompresja, IP3), `pss`/`pnoise` (szum toru, szum fazowy
  LO), `tran` do weryfikacji;
- **tabelę parametrów toru obok kolumny z budżetem**.

**Biblioteka `rfExample`** na serwerze jest pełna przykładów i bloków przydatnych
do projektowania, testowania i składania toru — zacznijcie od przejrzenia jej.
Procedury pomiarowe (jak zmierzyć IP3 mieszacza, jak ustawić analizy okresowe)
opisują m.in. dokumentacje Cadence i Spectre, instrukcje **SpectreRF workshop**,
dostępne na serwerze studenckim.

Taka podejście sprawdza się w rzeczywistym projekcie: pełny tor działa od
początku, a projektanci podmieniają w nim bloki jeden po drugim. Można łatwo
zidentyfikować który blok powoduje ewentualne problemy.

## 7. Poziomy ambicji

- **must** — twój blok działa w torze, jest zbudowany z elementów
  rzeczywistych i ma własne biasowanie, spełnia uzgodnioną specyfikację
  interfejsów, a jego parametry są zmierzone i porównane z budżetem;
- **should** — cały tor pracuje na własnych blokach zespołu, parametry toru
  zmierzone, budżet się domyka (albo wiecie dokładnie, dlaczego nie);
- **stretch** — podział na gałęzie I/Q i pojedyncza wstęga, pętla PLL w miejsce
  samego VCO, transmisja QPSK z pomiarem EVM, layout bloku, lub inne modyfikacje
  — do uzgodnienia z prowadzącym.

Na ocenę wystarcza *must*. *Should* jest tym, do czego zmierzamy zespołowo.
Niezrealizowanie *stretch* mimo jego wstępnej deklaracji nie powoduje obniżenia oceny. Pozwala
jednak wcześniej ustawić sobie cele i harmonogram.

## 8. Plan spotkań

Spotkania odbywają się co tydzień i są **obowiązkowe**. Większość poświęcimy na bieżącą konsultację.
Trzy spotkania **specjalne**:
1. organizacyjne
2. przegląd śródsemestralny
3. prezentacje końcowe

Wstępny harmonogram spotkań:

| Nr | Temat |
|---|---|
| **1** | Temat, tor, specyfikacja dana, zespoły i role. Karta projektu i kontrakt zespołowy do wypełnienia |
| 2 | Budżet toru i specyfikacja interfejsów — przegląd, zatwierdzenie karty projektu |
| 3 | Top-level testbench na blokach zastępczych: tor mierzy się od końca do końca |
| 4 | Projektowanie bloków, pierwszy przegląd: schemat i punkt pracy każdego bloku |
| 5 | Pierwsze podmiany — bloki wchodzą do toru pojedynczo |
| **6** | Przegląd śródsemestralny: stan toru, rozjazd z budżetem, decyzje korygujące |
| 7 | Projektowanie i poprawki |
| 8 | Pełny tor na własnych blokach, pomiary toru |
| 9 | Dopięcie pomiarów, zestawienie wyników, ocena rówieśnicza, szkic raportu i prezentacji |
| **10** | Prezentacje końcowe i porównanie torów |

## 9. Co należy oddać i jak będzie to oceniane

Ocena z projektu wynika z **końcowego raportu**. Na UPeL-u oddajesz:

- **raport ze swojej części projektu** w PDF. Jeśli zespół pisze jeden wspólny
  raport, wgraj całość i wskaż rozdział swojego autorstwa;
- **lider dodatkowo prezentację zespołową**, a w swoim raporcie osobną część
  o koordynacji: jak podzieliliście pracę, co się rozjechało ze specyfikacją
  albo z budżetem i jak to naprawiliście — z rejestrem decyzji i zmian jako
  załącznikiem.

W raporcie ze swojego bloku oceniane jest:

1. **zgodność z uzgodnioną specyfikacją** interfejsów i z przydzielonym
   budżetem (wzmocnienie, NF, IIP3, prąd);
2. **kompletność symulacji** — czy wykonałeś analizy, które dla tego bloku
   mają sens, i czy wyniki są porównane z tym, czego się spodziewałeś;
3. **uzasadnienie decyzji projektowych** — dlaczego taki punkt pracy, takie
   wymiary, taki kompromis. „Tak wyszło z optymalizacji" nie jest wystarczającą odpowiedzią;
4. **praca w torze** — czy blok działa w top-level testbenchu zespołu, nie tylko
   we własnym;
5. **jakość raportu** — opisane osie, jednostki, wnioski.

Planowana jest również *ocena rówieśnicza* jako **informacja zwrotna w zespole**.
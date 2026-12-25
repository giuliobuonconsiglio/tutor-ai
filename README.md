# 🩺 Tutor AI per le ripetizioni delle sbobine

## ⬇️ Scarica

| **[Scarica per Mac](https://github.com/giuliobuonconsiglio/tutor-ai/releases/download/v34/Tutor.AI.34.dmg)** | **[Scarica per Windows](https://github.com/giuliobuonconsiglio/tutor-ai/releases/latest/download/Tutor-AI-Windows.exe)** |
|---|---|
| Chip Apple (M1 o successivo), macOS 15 o successivo | Windows 10 o 11 a 64 bit |

Servono Internet e 6 GB liberi. Alla prima apertura una **Guida iniziale** ti accompagna passo per passo.

**Mac, prima apertura.** Apri il file scaricato e trascina Tutor AI in Applicazioni. Quando la apri il Mac la blocca, perché non arriva
dall'App Store: premi *Fine*, poi vai in *Impostazioni di Sistema → Privacy e sicurezza* e, in fondo, premi *Apri comunque*.

**Windows, prima apertura.** Apri il file scaricato. Se compare «PC protetto da Windows» premi *Ulteriori informazioni*, poi *Esegui
comunque*. Se invece il blocco arriva da *Controllo intelligente delle app*, Windows non permette eccezioni per una sola app.

Gli aggiornamenti arrivano dentro l'app, con un pulsante. Esami e registrazioni restano sul tuo computer.

## Cosa fa

Ripeti a voce un capitolo della sbobina; l'app:

1. **trascrive** la registrazione con **Whisper** (timestamp parola per parola, riempitivi inclusi);
2. calcola in locale le **metriche di fluenza**: velocità (parole/min), pause brevi/medie/lunghe,
   quota di tempo in pausa, pausa più lunga, riempitivi ("ehm", "uhm"), intercalari ("cioè",
   "praticamente"), ripetizioni ("il il", "che la che la") e un punteggio di fluenza 0–100;
3. manda a **DeepSeek** il capitolo della sbobina, la trascrizione con le pause marcate
   (`il nefrone [pausa 2.5s] è formato…`) e le metriche, chiedendo un voto 0–10 per ogni
   criterio della **griglia** (`rubric.json`), più concetti mancanti, errori rispetto alla sbobina,
   punti in cui ti sei bloccato, consigli e argomenti da rileggere;
4. calcola il **voto in trentesimi** e programma il **prossimo ripasso** con FSRS (come Anki), dentro un
   **piano di studio** costruito da DeepSeek fino alla data dell'esame.

> DeepSeek non accetta audio: riceve solo testo (trascrizione + metriche). L'audio resta sul tuo computer.

## Installazione dal codice (Mac)

```bash
brew install ffmpeg python@3.12          # ffmpeg serve a Whisper per leggere l'audio
cd tutor-ai
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                       # poi apri .env e incolla la tua DEEPSEEK_API_KEY
streamlit run app.py
```

Si apre il browser su `http://localhost:8501`. Alla prima trascrizione Whisper scarica il modello
(~1,6 GB per `large-v3-turbo`).

La chiave DeepSeek si crea su <https://platform.deepseek.com/api_keys>.

### 🖥️ App per Mac

```bash
xcode-select --install                     # solo se mancano gli strumenti di Apple
.venv/bin/python tools/mac/build.py        # crea «Tutor AI» in Applicazioni
```

Si apre con un doppio clic, in una finestra sua: avvia il tutor da sola e lo ferma quando chiudi la finestra. I dati restano
nella cartella del tutor (menu Tutor AI → «Mostra la cartella del tutor») e gli aggiornamenti valgono subito anche per l'app.
In fondo al menu scegli il tema: Auto (segue il computer), Chiaro o Scuro; resta scelto anche dopo aver chiuso l'app (`tutor/tema.py`).
I colori stanno in `tutor/theme.toml`, spazi e riquadri in `tutor/style.css`.
Se sposti la cartella, rilancia il secondo comando. In caso di problemi il registro è in `~/Library/Logs/Tutor AI.log`.

### 🎁 Copie per altri: pubblicare una versione

1. Aumenta `VERSIONE` e riscrivi `NOVITA.txt`. Se è cambiato `requirements.txt`, aggiorna anche gli elenchi dei componenti con
   `.venv/bin/python tools/mac/pack.py CARTELLA --componenti`.
2. Su GitHub: **Actions → Pubblica versione → Run workflow**. Prepara i pacchetti per Mac e Windows, li prova installandoli da zero e,
   se tutto va bene, li mette nella pagina **Releases**.

Le copie già installate cercano la versione nuova all'indirizzo in `AGGIORNAMENTI.txt` e mostrano il pulsante **Aggiorna**.
I pacchetti contengono solo il programma: mai chiave, esami o registrazioni.

- **Mac**: `tools/mac/pack.py` crea il `.dmg`. Programma e dati stanno in `~/Library/Application Support/Tutor AI`.
- **Windows**: `tools/win/pack.py` crea l'installazione. Programma e dati stanno in `%LOCALAPPDATA%\Tutor AI`; la finestra è di Edge e la
  voce si trascrive col processore, con faster-whisper.

## Come si usa

1. **🏁 Nuovo esame** (solo la prima volta): nome dell'esame, data, tipo di materia (preclinica o clinica),
   minuti di studio al giorno, giorni di riposo, e i file delle sbobine (.pdf, .docx, .txt, .md, anche più
   file insieme). L'app divide il testo in argomenti della lunghezza giusta per una ripetizione orale: usa i
   titoli se ci sono, altrimenti chiede a DeepSeek dove inizia ogni argomento (senza riscrivere il testo).
   Poi DeepSeek crea il **piano di studio**: ordine, priorità d'esame e giorno in cui studiare ogni
   argomento, introducendo tutto entro circa il 65% del tempo e lasciando gli ultimi giorni solo al ripasso.
2. **📅 Oggi**: come la schermata di un mazzo in Anki: ripassi scaduti + argomenti nuovi previsti dal piano,
   con limiti giornalieri e tempo stimato. "Inizia la sessione" ti porta da un argomento all'altro.
3. **🎙️ Ripeti**: per un argomento nuovo la sbobina è aperta (studia, poi chiudila); nei ripassi è nascosta.
   Registri l'esposizione ("Mi parli di…"), Whisper trascrive, il "commissario" DeepSeek valuta. Poi scegli
   **Di nuovo / Difficile / Bene / Facile**, con l'intervallo mostrato su ogni tasto come in Anki;
   l'app evidenzia il tasto suggerito dal voto (<18/30 → Di nuovo, 18-22 → Difficile, 23-26 → Bene,
   ≥27 → Facile). Ci sono anche **Rimanda a domani**, **Sospendi** e **Valuta senza registrare**.
4. **🗓️ Piano**: strategia e fasi, grafico del carico giornaliero (nuovi + ripassi), priorità da scegliere
   con un clic e tabella modificabile delle date; "Rigenera il piano da oggi" ripianifica gli argomenti non ancora studiati.
5. **📚 Argomenti**: il "browser" di Anki: modifica testo, sospendi/riattiva, **Dimentica** (torna nuovo),
   sposta la data del ripasso, elimina, aggiungi altre sbobine.
6. **📈 Statistiche**: voto medio, andamento, argomenti più deboli, ricordo stimato da FSRS, storico con audio.
7. **🆕 DeepSeek**: scegli il modello (predefinito `deepseek-flash` = V4.1 Flash all'ultimo aggiornamento),
   verifica quale modello risponde davvero, elenca i modelli della tua chiave e leggi le release e il
   changelog ufficiale di DeepSeek. Ogni valutazione salva il modello che l'ha prodotta. Accanto a ogni
   modello c'è il **costo stimato per preparare l'intero esame** (valutazioni previste da FSRS fino alla data
   d'esame × listino ufficiale DeepSeek, fuori punta e di punta).
8. **📊 Consumo token**: token usati da DeepSeek (oggi, 7 giorni, 30 giorni, totale), per attività e per modello,
   con stima dei costi secondo il listino (fascia di punta e fuori punta) e prezzi modificabili.
9. **⚙️ Opzioni**: come le opzioni del mazzo: nuovi al giorno, ripassi massimi, ritenzione desiderata,
   intervallo massimo, fuzz, valutazione automatica col tasto suggerito, sbobina nascosta nei ripassi.
   In 🗓️ Piano e in ⚙️ Opzioni puoi **cancellare**: solo il piano, piano e progressi, oppure l'intero esame.

## Scansioni, tabelle e PowerPoint (facoltativo)

Di base l'app prende il testo dei PDF: le pagine scansionate restano vuote e le tabelle possono uscire mescolate. In
**Nuovo esame** e in **Argomenti → Aggiungi sbobine** si può installare un componente in più, **Docling** (licenza MIT), che:

- riconosce il testo delle pagine scansionate (su Mac col riconoscimento di macOS, su Windows con RapidOCR), in italiano;
- ricostruisce le tabelle, riga per riga;
- apre i **.pptx**: una diapositiva conta come una pagina, note comprese (non legge il testo dentro le immagini).

Tutte le altre pagine restano identiche a prima. La lettura avviene sul computer: Internet serve solo per installarlo.
Sta nella cartella `lettore`, separato dalle librerie del tutor (`requirements-lettore*.lock`, con impronte); si toglie con
**Rimuovi il componente**. Senza, tutto funziona come sempre. Gli esami già creati non cambiano mai.

## Calendario e piano che si adatta

Già quando crei l'esame (e poi in ⚙️ Opzioni) hai un **cursore per ogni giorno della settimana**
(Riposo · Ridotto · Normale; il ridotto vale di default il 50% del tempo) e un **calendario mensile
cliccabile** fino alla data dell'esame: ogni clic su un giorno lo fa passare normale → ◐ ridotto → 🛌 riposo.
Le festività italiane (🎉) sono già segnate come riposo se lasci attiva l'opzione. In Opzioni puoi anche
aggiungere interi intervalli (viaggi, tirocinio, altri esami) e modificarli in tabella. Come gli *Easy Days* di Anki:

- nei giorni di riposo non ci sono né ripassi né argomenti nuovi, nei giorni ridotti ce ne sono meno;
- i ripassi FSRS vengono spostati sul giorno utile più vicino e meno carico rispetto alla sua capacità;
- **ogni modifica** a opzioni, calendario o data d'esame riadatta subito il piano (argomenti nuovi e ripassi),
  senza consumare token; se salti dei giorni, all'apertura dell'app gli argomenti rimasti indietro vengono
  ridistribuiti da oggi. "Rigenera il piano" in 🗓️ Piano rifà invece il piano da zero con DeepSeek.

## Ripetizione spaziata (FSRS)

Usa **FSRS**, lo stesso algoritmo di Anki moderno (libreria `fsrs`), adattato agli argomenti orali:
nessun passo in minuti (un argomento si ripete al massimo una volta al giorno), "Di nuovo" = domani, e
**nessun ripasso viene fissato dopo l'esame**: se l'intervallo la supererebbe, il ripasso cade
nell'ultima settimana prima dell'esame, nel giorno meno carico, e una volta sola per argomento.

**Ripassi adattati a te** (in ⚙️ Opzioni, `tutor/memoria.py`): con almeno 640 ripassi utili l'app può calcolare i parametri
FSRS dal tuo storico, con l'ottimizzatore incluso in `fsrs`. Li attiva solo se prevedono meglio di quelli standard su
argomenti tenuti da parte, mai con un esame nei 30 giorni successivi, e senza spostare le date già fissate. Si può
sempre tornare ai parametri standard. Il calcolo usa `torch`, che c'è sui Mac ma non su Windows. Quando elimini un esame
restano solo giorno e tasto di ogni ripasso, che servono a questo calcolo.

## Griglie d'esame (`rubric.json`)

Due profili, costruiti su come si valuta davvero un orale di Medicina e Chirurgia in Italia (criteri ispirati
ai descrittori di Dublino usati nei syllabus: conoscenza, applicazione, autonomia di giudizio, comunicazione).

**Materie precliniche** (Anatomia, Fisiologia, Biochimica, Istologia, Patologia generale…). Scaletta attesa:
definizione → struttura → funzione e meccanismi → regolazione → correlazioni cliniche.

| Criterio | Peso |
|---|---|
| Conoscenza e completezza | 25 |
| Correttezza e precisione (valori, rapporti anatomici) | 20 |
| Comprensione dei meccanismi, struttura-funzione | 15 |
| Impostazione dell'esposizione | 10 |
| Linguaggio tecnico-scientifico | 10 |
| Collegamenti e correlazioni cliniche | 5 |
| Fluenza e sicurezza (metriche Whisper) | 15 |

**Materie cliniche** (Medicina interna, Chirurgia, Pediatria, Farmacologia…). Scaletta attesa: definizione →
epidemiologia → eziologia → patogenesi/fisiopatologia → clinica → diagnosi → diagnosi differenziale →
terapia → complicanze e prognosi.

| Criterio | Peso |
|---|---|
| Conoscenza e completezza | 20 |
| Correttezza e sicurezza clinica (farmaci, dosi, controindicazioni) | 20 |
| Ragionamento fisiopatologico e clinico | 15 |
| Approccio diagnostico-terapeutico e diagnosi differenziale | 10 |
| Impostazione secondo la scaletta clinica | 10 |
| Linguaggio medico | 10 |
| Fluenza e sicurezza (metriche Whisper) | 15 |

**Voto in trentesimi**: totale/100 × 30 (60/100 = 18). Ogni errore *grave* toglie 2 punti e limita il voto a
24/30 al massimo; ogni errore *moderato* toglie 0,5. La **lode** richiede 30, totale ≥ 95, nessun errore
moderato o grave e fluenza ≥ 9/10. Fasce: <18 non superato, 18-21 sufficiente, 22-24 discreto, 25-27 buono,
28-29 ottimo, 30 eccellente. Il commissario restituisce anche un **giudizio a fine esame** e le **3 domande
che il professore farebbe subito dopo**. Tutto (pesi, ancore, penalità, soglie) è modificabile in `rubric.json`.

## Configurazione (`.env`)

| Variabile | Default | Note |
|---|---|---|
| `DEEPSEEK_MODEL` | `deepseek-flash` | DeepSeek V4.1 Flash; `deepseek-v4-pro` è più accurato e costa di più |
| `WHISPER_BACKEND` | `mlx` | `mlx` = veloce su Mac Apple Silicon; `faster` = faster-whisper, ovunque |
| `WHISPER_MODEL` | `large-v3-turbo` | `large-v3` è più preciso sui termini medici ma più lento |

## Note sulla misura della fluenza

- Whisper di solito "pulisce" gli ehm: l'app usa un prompt iniziale pieno di riempitivi per farglieli
  trascrivere, ma alcuni possono comunque sfuggire.
- Le pause si misurano come intervallo tra la fine di una parola e l'inizio della successiva; i
  timestamp di Whisper sono precisi a circa ±0,1–0,2 s.
- Il punteggio di fluenza locale è una formula trasparente in `tutor/fluency.py` (`_score`): puoi
  tararla sui tuoi dati.

## Test

```bash
pip install pytest && pytest -q
```

## Indicazioni personali per il piano

Quando crei l'esame, e poi in 🗓️ Piano → **✍️ Indicazioni personali per DeepSeek**, puoi scrivere cosa deve
tenere presente DeepSeek nel costruire il piano (es. "inizia dalla psicopatologia generale", "schizofrenia ad
alta priorità, la chiede sempre", "la NPI per ultima"). Il testo viene aggiunto al prompt ogni volta che il piano
viene creato o rigenerato. Calendario, giorni di riposo e data d'esame restano comunque rispettati.

## Priorità degli argomenti

In 🗓️ Piano → **Priorità** (e in 🎙️ Ripeti) scegli alta, media o bassa per ogni argomento. Le priorità scelte da te non
le cambiano né DeepSeek quando rigenera il piano né le domande d'esame. Di norma non spostano nulla. Se attivi
**Fai contare le priorità nel piano** (vale per quell'esame):
- dentro ogni materia gli argomenti nuovi ad alta priorità vengono prima, quelli a bassa per ultimi;
- la ritenzione desiderata sale di 3 punti per quelli ad alta e scende di 7 per quelli a bassa: più o meno ripassi;
- se i ripassi superano il limite del giorno, slittano i meno importanti.

Spegnendola tornano l'ordine e il ritmo di prima.

**Confronta i piani** → *Priorità* → *Confronta* simula l'esame tre volte (senza farle contare, con le predefinite, con le tue) e non cambia nulla.
Mostra tempo, pagine e giorno più pesante, ricordo per livello di priorità e quante domande sapresti, anche se resti
indietro. Le tue priorità non sono giudicate solo con le tue priorità: si guarda anche cosa succede se hai torto e, con almeno
20 domande vere in *Domande d'esame*, decidono quelle. Sotto una domanda su 100 l'app dice che la differenza non conta.

## Ritmo di studio

Il piano si regola sulle **ore al giorno** (in 🏁 Nuovo esame, in 🗓️ Piano e in ⚙️ Opzioni). Gli argomenti sono troppo diversi per
lunghezza per contarli: con lo stesso numero al giorno capitano giornate leggere e altre impossibili. Un **massimo di argomenti nuovi
al giorno** si può aggiungere, ma è facoltativo. Se preferisci contare gli argomenti, spegni «Carico equilibrato»: l'app dice se con quel
numero finisci in tempo e, se no, quanti ne servono. I cursori dei giorni della settimana regolano il carico (nuovi e ripassi): un giorno
ridotto ne ha una frazione, un giorno di riposo nessuno.

### Tempo di studio al giorno e «Carico equilibrato»

Le **ore di studio in un giorno normale** si scelgono in 🏁 Nuovo esame e si cambiano quando vuoi in 🗓️ Piano → *Tempo di studio al
giorno* (o in ⚙️ Opzioni). Da sole servono per le stime. Con **Carico equilibrato** il piano le rispetta: guarda quanto sono lunghi i
capitoli e non solo quanti sono, così le ore si somigliano da un giorno all'altro. L'app dice se le ore bastano e, se no, quante ne servono.
**Torna al piano di prima** annulla l'ultimo cambio.

🗓️ Piano → **Confronta i piani** simula fino all'esame il piano di adesso e il carico equilibrato a diverse ore al giorno (anche a quelle
che scrivi tu): ore e pagine medie, giorno più pesante, ultimo argomento nuovo, ricordo stimato. Consiglia il piano con il giorno più
pesante più leggero, tra quelli che finiscono in tempo e cedono al massimo 2 punti di ricordo, e con **Usa questo piano** lo applichi.
Nella stessa sezione, sotto *Priorità*, c'è il confronto sulle priorità.

## Info argomento (come "Info carta" di Anki)

Ogni argomento è una carta FSRS. Il pulsante **ℹ️ Info** (in 📚 Argomenti e in 🎙️ Ripeti) mostra stato,
prossimo ripasso, intervallo, stabilità, difficoltà, ricordo stimato, review, dimenticanze, tempi e voto medio,
la **curva di memoria** (probabilità di ricordo nel tempo, con le review colorate per tasto), i voti nel
tempo e la tabella di **tutte le review**.

## 🧪 Simulatore FSRS

Funziona come il simulatore FSRS di Anki, ma parte dal **piano che stai seguendo**, con le sue date. Con **Altre ore al giorno**
distribuisce di nuovo gli argomenti guardando quanto sono lunghi. Scegli anche giorni da simulare, argomenti in più, ripassi massimi,
ritenzione desiderata e intervallo massimo, e ottieni le curve di **tempo**, **pagine** e **review al giorno**, gli **argomenti
memorizzati** e il giorno più pesante. Puoi confrontare più simulazioni e applicare i parametri dell'ultima alle opzioni dell'esame.

## Indice dei capitoli (DeepSeek)

Quando crei un esame, **📑 Analizza le sbobine con DeepSeek** fa leggere a DeepSeek tutti i file, anche molto
lunghi, in due passaggi: prima legge i file a blocchi e trova le sezioni del testo, poi guarda l'indice intero
e le riunisce nei **capitoli d'esame completi**, come li chiede il professore (es. tutte le parti sulla
depressione, dalla clinica alla terapia, in un unico capitolo «Depressione»), riconoscendo le discipline (es.
Psichiatria, Neuropsichiatria infantile, Psicologia). Ogni capitolo diventa una carta da ripetere. Se l'indice non ti convince,
scrivi nel riquadro **✍️ Correzioni e preferenze per l'indice** cosa ha sbagliato DeepSeek o come preferisci i
capitoli (es. «Personalità e Disturbi di personalità separati», «escludi Argomenti test», «Psicologia: un
capitolo per lezione») e premi **🔁 Rifai l'indice con le mie indicazioni**: DeepSeek vede l'indice attuale e le
tue indicazioni, che hanno la precedenza sulle sue regole, e rifà solo la divisione in capitoli (pochi secondi,
senza rileggere le sbobine). Le indicazioni valgono anche per «🔄 Rifai» e restano salvate nell'esame. Il testo
originale non viene riscritto, viene solo tagliato all'inizio di ogni capitolo. Prima di creare il piano vedi
l'indice e puoi rinominare, escludere o unire capitoli. Se DeepSeek non risponde (es. credito esaurito, errore
402) l'app lo dice chiaramente e non crea nulla; puoi riprovare o usare **Dividi senza DeepSeek** (per titoli e
blocchi di ~2000 parole, meno preciso).

## Più esami insieme

In cima a **🧭 Tutti gli esami** c'è un interruttore per ogni esame. Un esame spento sparisce dal menu e non conta più in piani,
carichi, ripassi del giorno e statistiche sommate, ma argomenti, PDF, date e progressi restano salvati: riacceso, riparte da lì.
Se seguiva il piano combinato, gli altri esami si ridistribuiscono subito.

La pagina somma statistiche e carico di tutti gli esami in arrivo e consiglia come dividere lo studio.
Indichi le ore al giorno complessive e la pesantezza di ogni materia; l'app simula con FSRS sei divisioni del tempo e
confronta capitoli coperti e ricordo stimato il giorno di ciascun esame, senza sacrificare quello più vicino. Se le ore
non bastano dice quante ne servono. **Applica ai piani** scrive le date in tutti gli esami: da lì i piani si riadattano
insieme quando salti dei giorni o cambi il calendario. **Torna ai piani separati** annulla. Non usa DeepSeek. Un esame non
ancora caricato si può stimare dal numero di pagine, solo per confronto.

## 🎓 Simulazione d'esame e domande del professore

**🎓 Simulazione d'esame** estrae a sorpresa i capitoli (più spesso quelli ad alta priorità, con voti bassi o che
stai dimenticando). Rispondi a voce alla domanda d'apertura e agli approfondimenti che DeepSeek prepara su ciò che hai
detto; i giudizi arrivano solo alla fine. Voto unico = media dei voti degli argomenti, massimo 24 con un errore grave,
lode solo se la meritano tutti. Ogni risposta è salvata: puoi interrompere e riprendere. I ripassi non cambiano, a meno
che tu prema **Usa i risultati come ripassi**.

**La voce del commissario.** Le domande della simulazione vengono lette ad alta voce; si sceglie la voce nella pagina della
simulazione. Su Mac c'è subito quella del sistema; la voce naturale ([Kokoro](https://github.com/hexgrad/kokoro), modello
Apache 2.0, eseguito con [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx), MIT; la pronuncia usa espeak-ng e phonemizer, GPL 3)
si scarica una volta con il pulsante apposito, in un ambiente separato (cartella `voce/`), e funziona senza Internet. Le sigle e i nomi stranieri si correggono in `tutor/voce.py`
(`WORDS` e `NAMES`).

Se l'esame è un blocco di più materie scegli, per ciascuna, quanti argomenti estrarre e quante domande di approfondimento
fare (0 = la materia non esce); la scelta resta salvata per quell'esame e alla fine vedi anche la media per materia. La
materia è la parte del titolo prima di « · » (es. «Neurochirurgia · Idrocefalo»), che puoi correggere in 📚 Argomenti.

Dopo ogni ripetizione puoi rispondere a voce alle tre **domande del professore** e avere punteggio, errori e risposta
modello. Le ritrovi in 📈 Statistiche, nello storico.

## 🩹 Errori, ❓ domande d'esame, 📄 scheda finale

- **🩹 Errori**: errori e concetti mancanti di ripetizioni, domande e simulazioni diventano domande brevi (DeepSeek unisce
  quelle uguali e segna i ricorrenti). Rispondi a mente o a voce: due volte giuste in giorni diversi = imparata, sbagliata =
  torna in fondo. Si esportano in Anki come file di testo (File → Importa, tipo di nota «Base»).
- **❓ Domande d'esame**: incolla quelle dei colleghi. L'app le collega ai capitoli e alza la priorità (mai la abbassa): alta
  per i più chiesti (almeno 3 volte, o nel quarto più chiesto con almeno 2), almeno media per gli altri. Il commissario le usa
  nelle domande e i capitoli più chiesti escono più spesso nella simulazione.
- **📄 Scheda finale**: una pagina per capitolo con punti chiave, tuoi errori e domande più chieste, da leggere o stampare
  (file Word, un foglio A4 per capitolo). Compare in 📅 Oggi negli ultimi 3 giorni.

## ⏲️ Pomodoro

**⏲️ Pomodoro** alterna studio e pause a tempo: 25 minuti di studio, 5 di pausa e una pausa lunga di 15 ogni 4 pomodori, tutto modificabile. Il tempo si vede in cifre, su un quadrante analogico o in tutti e due i modi. Il conto lo tiene il
programma e non la pagina, quindi va avanti anche in un'altra app; a ogni cambio c'è un suono. In tutte le altre pagine compare nel menu. Se il computer va in stop
durante lo studio il conto si ferma. Con una sessione di *Concentrazione* aperta, nelle pause si ferma anche la webcam: niente avvisi e niente distrazioni contate.
Il codice è in `tutor/pomodoro.py`.

## 📖 Leggi: la sbobina dentro l'app

**📖 Leggi** apre il PDF alle pagine dell'argomento. Con *Importante* (tasto 1) e *Non lo chiedono* (tasto 2) trascini sulle frasi; con *Togli* (3)
le ripulisci. Le parti che all'esame non chiedono arrivano a DeepSeek come **saltate apposta**: non contano come dimenticate nella
valutazione e nella simulazione, e non diventano domande, errori da ripassare o punti della scheda finale. Le importanti, se le
ometti, vanno in cima ai concetti mancanti, senza cambiare i punteggi, e hanno la precedenza nella scheda.

L'app conserva i PDF da quando crei l'esame (`data/sbobine/`). Per gli esami creati prima, *Collega i PDF delle sbobine* li riconosce dal testo:
argomenti, piano e ripassi non cambiano. La vista *Testo* funziona anche senza PDF, con i Word e con le scansioni.
Il codice è in `tutor/reader.py` e `tutor/reader_ui/`; le pagine le disegna pdf.js di Mozilla 6.5.438 (licenza Apache 2.0), incluso nell'app.

### Checkpoint

Con *Checkpoint* acceso leggi una sezione alla volta: a fine sezione il testo si copre, ripeti a voce o per iscritto ciò che ricordi e
DeepSeek, che riceve solo quella sezione senza le parti che non chiedono, dice in breve che cosa manca, con il rimando al punto della sbobina. Senza DeepSeek confronti tu
con il testo e segni con *Mi mancava* le frasi dimenticate. A fine argomento tornano solo i punti mancati, poi c'è la ripetizione orale completa. I checkpoint
non danno voti e non contano come ripassi; negli argomenti già studiati partono spenti. Il loro costo è nella stima in *DeepSeek*. Il codice è in `tutor/checkpoint.py`.

Le sezioni non vanno a pagine ma ad argomenti (`tutor/sezioni.py`): seguono i titoli della sbobina, uniscono i pezzi brevi e, nei tratti lunghi senza titoli,
si fermano dove cambia il discorso. Questi punti li sceglie DeepSeek tra le frasi numerate, una volta sola per argomento; se è spento o non risponde, l'app confronta
le parole prima e dopo ogni frase (sul modello di TextTiling, Hearst 1997). In *Regola* scegli sezioni brevi, medie o lunghe.

## 👁️ Concentrazione (solo app per Mac)

**👁️ Concentrazione** usa la webcam per capire se stai guardando lo schermo, anche mentre studi in un'altra app: segue la
**direzione degli occhi** (le iridi, compensando la testa: girarla mentre guardi lo schermo non conta), gli occhi chiusi e se non c'è nessuno. La prima
volta si calibra seguendo dei puntini; *Vedi dove guardo* mostra un puntino che segue lo sguardo. L'errore è di qualche centimetro. Quando ti distrai partono un **meme**, un **video** e uno o più
**suoni** (tuoi o del Mac): scegli tu quali, anche tutti insieme, finché non torni a guardare. Audio e video possono ripartire ogni volta da capo o riprendere da dove si erano interrotti. Puoi anche solo contare il tempo. Con *Studio su carta* guardare il foglio vale come
concentrazione. **Statistiche** riporta tempo concentrato e non concentrato, per giorno, per esame e per sessione, e che cosa ti ha distratto. Se scegli *Che cosa studi*
(in *Ripeti* cambia da sé) vedi anche su quali argomenti ti distrai di più e in quante sessioni conviene dividerli.

Gira tutto sul Mac: le immagini della webcam non vengono salvate né inviate. Le iridi le trova `tools/mac/Iridi.mlpackage`, cioè il Face Landmarker di
Google MediaPipe (licenza Apache 2.0) convertito in Core ML. Il codice è in `tools/mac/sguardo.swift` (dove guardi), `tools/mac/concentrazione.swift` (misura, avvisi) e `tutor/concentrazione.py` (archivio e statistiche). Prove senza webcam:
`"Tutor AI.app/Contents/MacOS/Tutor AI" --prova-concentrazione [foto…]`.

## Carico previsto in pagine

Ovunque compaia il carico (📅 Oggi, Piano, 🧪 Simulatore, 🧭 Tutti gli esami) accanto al tempo ci sono le **pagine**, divise
in nuove e di ripasso. I grafici si possono vedere in pagine o in tempo. Le pagine sono quelle del file originale; se non
sono note si stimano dalle parole (480 a pagina).

## Pagine

Ogni capitolo riporta le **pagine** del file originale (quante e da quale a quale, es. "6,5 pag. (p. 12–18)"):
nell'indice, in 📚 Argomenti, in 🗓️ Piano, in 📅 Oggi e in ℹ️ Info. Per i PDF sono le pagine vere; per .docx e
.txt sono stimate (~400 parole a pagina). Il controllo del ritmo dice anche quante pagine nuove al giorno farai.

## Indice: capitoli d'esame anche quando titoli e paragrafi si somigliano

Nelle sbobine i titoli dei capitoli e dei paragrafi hanno spesso la stessa formattazione, e DeepSeek tendeva a
fare un capitolo per ogni paragrafo (es. la depressione in 5 capitoli). Ora il secondo passaggio funziona così:

1. **Unione automatica**: i pezzi consecutivi della stessa malattia («Schizofrenia – clinica», «Schizofrenia – terapia»)
   e quelli che sono solo un aspetto («Terapia», «Diagnosi differenziale») vengono uniti prima di chiedere a DeepSeek.
2. **Prompt con l'errore spiegato**: DeepSeek riceve un esempio di indice sbagliato e lo stesso indice corretto,
   le regole (gli aspetti non sono capitoli, sottotipi e sindromi stanno nel loro gruppo…) e quanti capitoli
   aspettarsi (circa uno ogni 4000 parole).
3. **Controlli**: se il sommario ha troppi capitoli, spezza la stessa malattia o usa un aspetto come capitolo,
   DeepSeek riceve l'elenco degli errori e corregge (fino a 3 tentativi). Se non ci riesce, l'app unisce da sola
   i capitoli della stessa malattia.
4. **📖 Indice di riferimento (facoltativo)**: nel modulo «Nuovo esame» puoi caricare il PDF dei riassunti (prendo
   il sommario dalle prime pagine) o incollare il programma: DeepSeek usa quelle voci come capitoli.

Prova reale senza rileggere le sbobine: `.venv/bin/python tools/prova_indice.py` (aggiungi `--ref` per usare il
sommario dei riassunti).

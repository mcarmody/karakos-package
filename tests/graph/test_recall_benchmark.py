"""Benchmark and cut-off tests for prompt recall (300+ facts, 30 questions)."""
import os

import pytest

from lib.graph import recall as R
from lib.graph.store import open_graph

# 320 invented facts across 32 fictional topics/entities (10 facts each).
TOPICS = [
    ("Harbor Ferry", "location", [
        "Harbor Ferry departs pier four every thirty minutes on weekdays",
        "Harbor Ferry ticket machine accepts contactless cards and coins",
        "Harbor Ferry winter schedule starts on November fifteenth",
        "Harbor Ferry bicycle rack holds twelve bikes on the lower deck",
        "Harbor Ferry coffee kiosk sells oat lattes until noon",
        "Harbor Ferry night crossing runs at ten and eleven pm",
        "Harbor Ferry parking lot closes twenty minutes after last arrival",
        "Harbor Ferry monthly pass costs sixty five dollars",
        "Harbor Ferry captain announcements mention wind speed",
        "Harbor Ferry upper deck benches are freshly painted teal",
    ]),
    ("Cedar Library", "location", [
        "Cedar Library opens at nine am Monday through Saturday",
        "Cedar Library seed exchange drawer sits near the front desk",
        "Cedar Library quiet study room requires a free reservation",
        "Cedar Library printer charges ten cents per black page",
        "Cedar Library book club meets every third Thursday evening",
        "Cedar Library return slot stays open during holidays",
        "Cedar Library children corner hosts story hour at ten thirty",
        "Cedar Library digital loans expire after twenty one days",
        "Cedar Library basement holds local newspaper microfilms",
        "Cedar Library patio benches overlook the maple grove",
    ]),
    ("Sourdough Starter", "thing", [
        "Sourdough Starter feeds at a one two two ratio with rye flour",
        "Sourdough Starter lives on the cool north pantry shelf",
        "Sourdough Starter peaks four hours after feeding at seventy degrees",
        "Sourdough Starter discard goes into weekend scallion pancakes",
        "Sourdough Starter jar lid stays loosely resting for airflow",
        "Sourdough Starter travels inside a small mason jar in a cooler",
        "Sourdough Starter refreshes weekly when kept refrigerated",
        "Sourdough Starter smells like green apples when ready to bake",
        "Sourdough Starter hydration stays at one hundred percent",
        "Sourdough Starter reserve dried flakes sit in a sealed tin",
    ]),
    ("Greenhouse", "location", [
        "Greenhouse heater clicks on whenever temperature drops below forty five",
        "Greenhouse drip line waters tomato beds at six am daily",
        "Greenhouse shade cloth goes up during late June heatwaves",
        "Greenhouse vent opener uses a wax cylinder piston",
        "Greenhouse potting bench stores vermiculite and cedar labels",
        "Greenhouse basil trays sprout within seven days of sowing",
        "Greenhouse gutter barrel collects rainwater for seedlings",
        "Greenhouse east shelf holds overwintering rosemary pots",
        "Greenhouse thermometer probe hangs at canopy height",
        "Greenhouse gravel floor drains rapidly after watering",
    ]),
    ("Kitchen Remodel", "project", [
        "Kitchen Remodel cabinet fronts are unfinished white oak",
        "Kitchen Remodel backsplash uses matte cream subway tile",
        "Kitchen Remodel induction cooktop needs a forty amp circuit",
        "Kitchen Remodel plumber scheduled rough in for March eighth",
        "Kitchen Remodel faucet has a pull down brushed nickel sprayer",
        "Kitchen Remodel island overhang seats three stools comfortably",
        "Kitchen Remodel pantry pullout baskets hold dry grains",
        "Kitchen Remodel electrician moved the microwave outlet inside",
        "Kitchen Remodel countertop slab is honed soapstone",
        "Kitchen Remodel under cabinet lights are warm 2700 kelvin",
    ]),
    ("Commuter Bike", "device", [
        "Commuter Bike rear tire pressure should stay at fifty five psi",
        "Commuter Bike chain gets dry wax lubricant every two hundred miles",
        "Commuter Bike front dynamo hub powers the fender headlight",
        "Commuter Bike spare inner tube uses a forty eight mm presta valve",
        "Commuter Bike brake pads were replaced with organic compound",
        "Commuter Bike pannier rack clips fit standard canvas bags",
        "Commuter Bike bell mounts on the left side near the grip",
        "Commuter Bike lock key hangs on the brass hallway hook",
        "Commuter Bike saddle height measures seventy three centimeters",
        "Commuter Bike tune up happens each April before rainy rides",
    ]),
    ("Maya Okafor", "person", [
        "Maya Okafor prefers chamomile tea after seven in the evening",
        "Maya Okafor runs five miles along the seawall every Tuesday",
        "Maya Okafor allergy list includes shellfish and kiwi fruit",
        "Maya Okafor birthday falls on October fourteenth",
        "Maya Okafor keeps spare reading glasses in the kitchen drawer",
        "Maya Okafor swims laps at the community pool on Fridays",
        "Maya Okafor works remotely on Mondays and Thursdays",
        "Maya Okafor favorite novel is a maritime mystery from 1984",
        "Maya Okafor wears size eight hiking boots with wool socks",
        "Maya Okafor visits the Saturday produce market before nine",
    ]),
    ("Tomas Reyes", "person", [
        "Tomas Reyes teaches introductory pottery on Wednesday nights",
        "Tomas Reyes keeps cedar woodchips for smoking trout",
        "Tomas Reyes prefers medium roast pour over coffee without sugar",
        "Tomas Reyes left knee appreciates flat trails after long runs",
        "Tomas Reyes sketchbook travels inside his olive canvas satchel",
        "Tomas Reyes birthday falls on May third",
        "Tomas Reyes collects vintage field guides for coastal birds",
        "Tomas Reyes cooks lentil soup with smoked paprika on Sundays",
        "Tomas Reyes plays acoustic guitar chords in open G tuning",
        "Tomas Reyes bikes to the studio unless wind exceeds twenty knots",
    ]),
    ("Solar Inverter", "device", [
        "Solar Inverter status page listens on documentation address 192.0.2.15",
        "Solar Inverter green LED blinks slowly during grid export",
        "Solar Inverter breaker sits in slot fourteen of the main panel",
        "Solar Inverter warranty runs for twelve years from installation",
        "Solar Inverter peak summer output reaches six point four kilowatts",
        "Solar Inverter firmware updates apply only during daylight hours",
        "Solar Inverter cooling fan cleans with compressed air each fall",
        "Solar Inverter shuts down automatically during grid outages",
        "Solar Inverter daily log resets at midnight local time",
        "Solar Inverter manual PDF lives in the utilities folder",
    ]),
    ("Heat Pump", "device", [
        "Heat Pump air filter size is twenty by twenty five by four inches",
        "Heat Pump filter replacement happens every ninety days",
        "Heat Pump defrost cycle puffs brief white steam in winter",
        "Heat Pump thermostat setback drops two degrees overnight",
        "Heat Pump outdoor unit keeps two feet clearance from shrubs",
        "Heat Pump condensate drain line flushes with vinegar in spring",
        "Heat Pump quiet mode reduces fan speed after ten pm",
        "Heat Pump refrigerant check is scheduled every three years",
        "Heat Pump auxiliary strip engages below twenty eight degrees",
        "Heat Pump remote sensor sits in the north upstairs bedroom",
    ]),
    ("Espresso Machine", "device", [
        "Espresso Machine water tank uses filtered soft water only",
        "Espresso Machine group head backflushes every Sunday evening",
        "Espresso Machine brew temperature stays set at ninety three Celsius",
        "Espresso Machine descaling cycle runs every four months",
        "Espresso Machine basket dose weighs eighteen grams of beans",
        "Espresso Machine steam wand purges immediately after frothing",
        "Espresso Machine portafilter gasket replaced last September",
        "Espresso Machine shot target yields thirty six grams in twenty eight seconds",
        "Espresso Machine grinder burr setting rests at mark eleven",
        "Espresso Machine warmup timer switches on at six fifteen am",
    ]),
    ("Compost Bin", "thing", [
        "Compost Bin ratio balances three parts dry leaves to one part greens",
        "Compost Bin tumbler rotates twice every Saturday morning",
        "Compost Bin never receives citrus peels in large batches",
        "Compost Bin finished humus sifts through half inch hardware cloth",
        "Compost Bin moisture level should feel like a wrung sponge",
        "Compost Bin winter insulation wraps in burlap and straw bales",
        "Compost Bin coffee grounds come from the corner roaster bucket",
        "Compost Bin lid latch prevents raccoons from opening it",
        "Compost Bin thermometer hits one hundred forty degrees in peak phase",
        "Compost Bin harvest spreads over raised beds in early March",
    ]),
    ("Piano Lessons", "project", [
        "Piano Lessons take place Fridays at four thirty pm",
        "Piano Lessons instructor uses the blue conservatory workbook",
        "Piano Lessons metronome practice starts at sixty beats per minute",
        "Piano Lessons winter recital is scheduled for December thirtieth",
        "Piano Lessons tuner visits once a year every August",
        "Piano Lessons bench hides spare sheet music notebooks",
        "Piano Lessons warmup includes C major and G major scales",
        "Piano Lessons monthly tuition bills on the first business day",
        "Piano Lessons duet piece requires four hands accompaniment",
        "Piano Lessons nail trimming helps clean finger articulation",
    ]),
    ("Sailboat", "device", [
        "Sailboat mooring number is slip twenty seven in north basin",
        "Sailboat hull antifouling paint renews every twenty four months",
        "Sailboat jib halyard rope length measures forty two feet",
        "Sailboat bilge float switch tests before every weekend launch",
        "Sailboat marine radio monitors channel sixteen by default",
        "Sailboat winter cover tarp ties with bungee cords along stanchions",
        "Sailboat outboard engine oil changes every fifty running hours",
        "Sailboat cockpit cushions dry indoors after salt spray",
        "Sailboat anchor chain length marks every ten feet with red tape",
        "Sailboat registration sticker expires at the end of June",
    ]),
    ("Router", "device", [
        "Router management portal responds at 198.51.100.1 on the LAN",
        "Router guest Wi-Fi VLAN isolates visitor phones from printers",
        "Router UPS battery backup keeps fiber modem online forty minutes",
        "Router channel width stays at eighty megahertz on five gigahertz",
        "Router automatic config backup exports every Sunday night",
        "Router DNS forwarder uses encrypted upstream resolvers",
        "Router Ethernet port three feeds the upstairs study switch",
        "Router firmware maintenance window opens at three am Mondays",
        "Router mounting bracket bolts beneath the hall closet shelf",
        "Router fiber optic patch cord avoids sharp bends inside tray",
    ]),
    ("Tax Filing", "project", [
        "Tax Filing quarterly estimated payment falls on April fifteenth",
        "Tax Filing home office square footage measures one hundred forty",
        "Tax Filing donation receipts gather in the annual ledger folder",
        "Tax Filing accountant requests W2 forms by February twentieth",
        "Tax Filing mileage log tracks charitable driving trips",
        "Tax Filing property tax escrow statement arrives in January",
        "Tax Filing retirement contribution deadline matches filing date",
        "Tax Filing solar credit documentation stays archived seven years",
        "Tax Filing bank interest 1099 downloads from the statements portal",
        "Tax Filing state return files electronically after federal review",
    ]),
    ("Bakery Website", "project", [
        "Bakery Website menu page updates Thursday afternoons",
        "Bakery Website contact form routes orders to the catering mailbox",
        "Bakery Website font pairing uses serif headers and sans body",
        "Bakery Website allergen badge flags wheat nuts dairy and sesame",
        "Bakery Website staging preview deploys automatically on pull requests",
        "Bakery Website hero photo compresses to under two hundred kilobytes",
        "Bakery Website holiday preorders close forty eight hours early",
        "Bakery Website domain renewal executes every October",
        "Bakery Website uptime monitor pings the health endpoint every five minutes",
        "Bakery Website footer displays pickup window hours clearly",
    ]),
    ("Garden Shed", "location", [
        "Garden Shed padlock combination rotates every spring season",
        "Garden Shed south wall rack hangs long handled digging forks",
        "Garden Shed lower shelf stores terracotta pots sorted by diameter",
        "Garden Shed solar puck light charges on the eave bracket",
        "Garden Shed cedar roof shingles treat with linseed oil annually",
        "Garden Shed seed packets file alphabetically inside a metal box",
        "Garden Shed watering can spout holds a brass fine rose nozzle",
        "Garden Shed workbench vice clamps pruning shears for sharpening",
        "Garden Shed floor joists sit on concrete pier blocks above soil",
        "Garden Shed door latch adjusts when winter humidity swells wood",
    ]),
    ("Cabin Trip", "project", [
        "Cabin Trip packing list includes dry firewood and headlamps",
        "Cabin Trip water shutoff valve turns clockwise under the porch",
        "Cabin Trip gravel driveway requires slow speed after heavy frost",
        "Cabin Trip lockbox sits beside the birch tree on the left",
        "Cabin Trip propane tank gauge checks before arrival each Friday",
        "Cabin Trip wood stove flue damper opens fully during lighting",
        "Cabin Trip grocery stop happens at the valley coop on route nine",
        "Cabin Trip checkout sweep vacuums rugs and locks storm shutters",
        "Cabin Trip cell reception works strongest near the north window",
        "Cabin Trip kayak paddles lean inside the boathouse rafters",
    ]),
    ("Raised Beds", "thing", [
        "Raised Beds lumber uses untreated two by eight western red cedar",
        "Raised Beds north box rotates garlic and shallots every October",
        "Raised Beds middle box grows bush beans and climbing snap peas",
        "Raised Beds south box holds cherry tomatoes and marigold borders",
        "Raised Beds pathway chips top up with arborist mulch annually",
        "Raised Beds soil depth measures sixteen inches above hardware cloth",
        "Raised Beds hoop arches support insect netting over brassicas",
        "Raised Beds corner brackets bolt with galvanized carriage screws",
        "Raised Beds autumn cover crop sows crimson clover and winter rye",
        "Raised Beds drip emitters space every twelve inches along rows",
    ]),
    ("Rain Barrel", "thing", [
        "Rain Barrel capacity holds fifty five gallons beneath the gutter",
        "Rain Barrel mesh screen keeps maple seeds and mosquitoes outside",
        "Rain Barrel overflow hose directs excess water to the fern bed",
        "Rain Barrel brass spigot adapts to standard garden hose threads",
        "Rain Barrel winterizes by draining completely before first hard freeze",
        "Rain Barrel cinderblock base raises height for gravity pressure",
        "Rain Barrel diverter kit installs forty inches above ground level",
        "Rain Barrel dark olive plastic slows algae growth in bright sun",
        "Rain Barrel gasket washer replaces when slow drips start",
        "Rain Barrel fills completely after half an inch of steady rainfall",
    ]),
    ("Blueberry Patch", "plant", [
        "Blueberry Patch soil acidity targets pH between four point five and five",
        "Blueberry Patch netting drapes over PVC hoops before fruit turns purple",
        "Blueberry Patch pine needle mulch refreshes every early spring",
        "Blueberry Patch varieties include Duke, Bluecrop and Elliott",
        "Blueberry Patch pruning removes woody canes older than six years",
        "Blueberry Patch sulfur amendment applies cautiously in late autumn",
        "Blueberry Patch shallow roots prefer consistent dampness in July",
        "Blueberry Patch harvest peaks between late June and early August",
        "Blueberry Patch bees pollinate blossoms heavily during sunny mornings",
        "Blueberry Patch spacing allows four feet between mature bushes",
    ]),
    ("Pottery Studio", "location", [
        "Pottery Studio electric kiln fires cone six glaze loads overnight",
        "Pottery Studio wedging table surface uses thick canvas over plaster",
        "Pottery Studio clay reclaim bucket settles slips under clean water",
        "Pottery Studio open shelf time runs Tuesdays from six to nine pm",
        "Pottery Studio wheel splash pans rinse before leaving each session",
        "Pottery Studio bisque firing schedule posts on the hallway chalkboard",
        "Pottery Studio glaze room requires respirator masks when mixing dry powder",
        "Pottery Studio apron hooks line the brick alcove beside the sink",
        "Pottery Studio membership dues auto pay on the fifteenth",
        "Pottery Studio drying rack covers fragile handles with thin plastic",
    ]),
    ("Farmers Market", "location", [
        "Farmers Market operates Saturdays from eight am until one pm",
        "Farmers Market mushroom vendor sells chanterelles near the oak tree",
        "Farmers Market apple orchard booth accepts cash and token chips",
        "Farmers Market sourdough stand sells out of seeded boules by ten",
        "Farmers Market parking behind the firehall opens free on weekends",
        "Farmers Market honey jar stall brings blackberry and clover blends",
        "Farmers Market flower bunch bucket offers dahlias in September",
        "Farmers Market rain policy moves tents underneath the pavilion roof",
        "Farmers Market cheese vendor samples aged cheddar on rye crackers",
        "Farmers Market compost drop accepts clean kitchen scraps weekly",
    ]),
    ("Book Club", "project", [
        "Book Club selects rotating genres across history fiction and essays",
        "Book Club meeting host prepares tea and savory biscuits",
        "Book Club reading pace aims for roughly sixty pages each week",
        "Book Club voting poll closes forty eight hours before meetings",
        "Book Club paperback swap basket sits on the side table",
        "Book Club December gathering skips reading for favorite poems",
        "Book Club notes archive summarizes main questions from each book",
        "Book Club attendance averages nine neighbors per session",
        "Book Club summer picnic meets at the botanical meadow pavilion",
        "Book Club next title is an anthology of coastal short stories",
    ]),
    ("Electric Car", "device", [
        "Electric Car home charger supplies seven point two kilowatts AC",
        "Electric Car daily charge cap limits battery to eighty percent",
        "Electric Car tire rotation completes every seven thousand miles",
        "Electric Car cabin filter swaps cleanly behind the glovebox",
        "Electric Car off peak charging window begins at eleven pm",
        "Electric Car emergency mobile cord rides beneath the trunk mat",
        "Electric Car windshield wiper blades measure twenty six and sixteen",
        "Electric Car preconditioning schedule warms seats at seven thirty am",
        "Electric Car winter tires mount on dedicated alloy rims",
        "Electric Car roof crossbars install quickly for ski box trips",
    ]),
    ("Dog Walking", "project", [
        "Dog Walking morning loop covers two miles through alder trail",
        "Dog Walking reflective harness clips on before dusk outings",
        "Dog Walking treat pouch keeps freeze dried salmon cubes",
        "Dog Walking rainy day towel waits on the mudroom radiator",
        "Dog Walking paw balm protects pads from road salt in January",
        "Dog Walking water bottle folds silicon bowl onto leash handle",
        "Dog Walking vet checkup reminder triggers every eleven months",
        "Dog Walking tick inspection checks behind ears and between toes",
        "Dog Walking kennel boarding requires up to date vaccine card",
        "Dog Walking evening stroll pauses by the harbor overlook bench",
    ]),
    ("Photo Archive", "project", [
        "Photo Archive folder naming follows YYYY MM DD event slug format",
        "Photo Archive raw files mirror nightly to the offsite backup drive",
        "Photo Archive annual print book exports in early December",
        "Photo Archive duplicate checker hashes files before moving folders",
        "Photo Archive family portraits tag with full names and locations",
        "Photo Archive scanned film negatives store at 2400 dpi TIFF",
        "Photo Archive shared album link refreshes after each major trip",
        "Photo Archive catalog database compacts quarterly after imports",
        "Photo Archive color profile exports sRGB for web gallery uploads",
        "Photo Archive camera clock syncs to UTC before crossing zones",
    ]),
    ("Emergency Kit", "thing", [
        "Emergency Kit water jugs rotate fresh every six months",
        "Emergency Kit crank radio charges phones via USB A port",
        "Emergency Kit headlamp batteries swap every autumn time change",
        "Emergency Kit first aid pouch checks adhesive and sterile pads",
        "Emergency Kit printed contact sheet lists neighbor phone numbers",
        "Emergency Kit wool blankets pack inside waterproof dry bags",
        "Emergency Kit manual can opener stays taped to the food bin",
        "Emergency Kit camp stove uses small butane canisters stored cool",
        "Emergency Kit glow sticks replace expired packs every three years",
        "Emergency Kit whistle attaches directly to the backpack strap",
    ]),
    ("Weekly Dinners", "project", [
        "Weekly Dinners planning happens Sunday afternoons after lunch",
        "Weekly Dinners Wednesday menu always features fast soup or pasta",
        "Weekly Dinners Friday rotates homemade pizza and fish tacos",
        "Weekly Dinners grocery list groups items by store aisle order",
        "Weekly Dinners freezer holds labeled portions of vegetable stock",
        "Weekly Dinners spice rack refills cumin paprika and coriander",
        "Weekly Dinners salad dressing whisks olive oil lemon and mustard",
        "Weekly Dinners leftovers pack straight into glass lunch bowls",
        "Weekly Dinners rice cooker timers start twenty minutes before serving",
        "Weekly Dinners guests always appreciate mild spice for kids",
    ]),
    ("Neighborhood Tool", "service", [
        "Neighborhood Tool library lends ladders pressure washers and saws",
        "Neighborhood Tool checkout period lasts seven calendar days",
        "Neighborhood Tool late fee waives with a quick courtesy message",
        "Neighborhood Tool tile saw blade requires wet sponge cooling",
        "Neighborhood Tool membership welcomes any resident on the block",
        "Neighborhood Tool donation shelf accepts sturdy clamps and bits",
        "Neighborhood Tool Saturday pickup window opens ten to twelve",
        "Neighborhood Tool extension cord reel measures one hundred feet",
        "Neighborhood Tool post hole digger needs two people on clay soil",
        "Neighborhood Tool inventory spreadsheet updates after repairs",
    ]),
    ("Music Room", "location", [
        "Music Room acoustic panels mount along early reflection walls",
        "Music Room humidifier holds forty five percent relative humidity",
        "Music Room cable drawer coils XLR and quarter inch leads neatly",
        "Music Room desk lamp uses dimmable flicker free LED bulb",
        "Music Room vinyl shelf sorts jazz classical and folk separately",
        "Music Room folding stand stores under the upright piano bench",
        "Music Room headphones hang from the padded walnut desk hook",
        "Music Room audio interface buffer size sets to 128 samples",
        "Music Room practice log tracks daily minutes and tempo targets",
        "Music Room metronome click routes separately to studio monitors",
    ]),
]

# 22 matched questions: (query, expected substring in at least one recalled fact)
MATCHED_QUESTIONS = [
    ("When does Harbor Ferry leave pier four?", "every thirty minutes"),
    ("What is the Sourdough Starter feeding ratio?", "one two two"),
    ("What temperature triggers the Greenhouse heater?", "forty five"),
    ("What size is the Heat Pump air filter?", "twenty by twenty five"),
    ("What time are Piano Lessons on Fridays?", "four thirty"),
    ("What is the Sailboat mooring slip number?", "twenty seven"),
    ("What address does the Router portal use?", "198.51.100.1"),
    ("What is the Solar Inverter warranty length?", "twelve years"),
    ("When is Maya Okafor birthday?", "October fourteenth"),
    ("What does Tomas Reyes teach on Wednesdays?", "pottery"),
    ("What pressure for the Commuter Bike rear tire?", "fifty five psi"),
    ("What ratio for the Compost Bin?", "three parts dry leaves"),
    ("What temperature for the Espresso Machine?", "ninety three Celsius"),
    ("What soil pH does the Blueberry Patch need?", "four point five"),
    ("When does the Farmers Market operate?", "eight am until one pm"),
    ("What is the Electric Car daily charge cap?", "eighty percent"),
    ("Where is the Cabin Trip water shutoff valve?", "under the porch"),
    ("How deep is the soil in the Raised Beds?", "sixteen inches"),
    ("How many gallons does the Rain Barrel hold?", "fifty five gallons"),
    ("What folder format does the Photo Archive use?", "YYYY MM DD"),
    ("When is the Kitchen Remodel plumber rough in?", "March eighth"),
    ("What is the Cedar Library printer charge?", "ten cents"),
]

# 8 unmatched questions (no matching fact in the graph, including small talk)
UNMATCHED_QUESTIONS = [
    "thanks",
    "ok sounds good",
    "hello there",
    "What is the capital of Kazakhstan?",
    "How do quantum computers factor primes?",
    "Did the orbital telescope detect methane on Europa?",
    "Recommend a medieval chess opening against Sicilian",
    "Explain macroeconomic inflation volatility in 1978",
]


@pytest.fixture(scope="module")
def benchmark_store(tmp_path_factory):
    root = tmp_path_factory.mktemp("recall_bench")
    store = open_graph(root / "data", create=True)
    with store.write() as conn:
        eid = 1
        oid = 1
        for name, kind, facts in TOPICS:
            conn.execute(
                "INSERT INTO entities(id, name, name_norm, kind, importance, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 6.0, '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')",
                (eid, name, name.lower(), kind),
            )
            for idx, text in enumerate(facts):
                conn.execute(
                    "INSERT INTO observations(id, kind, content, entity_id, importance, source, "
                    "created_at, inserted_at, updated_at) "
                    "VALUES (?, 'fact', ?, ?, 6.0, 'write', ?, ?, ?)",
                    (
                        oid,
                        text,
                        eid,
                        f"2026-12-{(idx % 28) + 1:02d}T12:00:00Z",
                        f"2026-12-{(idx % 28) + 1:02d}T12:00:00Z",
                        f"2026-12-{(idx % 28) + 1:02d}T12:00:00Z",
                    ),
                )
                oid += 1
            eid += 1
    assert sum(len(f) for _, _, f in TOPICS) >= 300
    assert len(MATCHED_QUESTIONS) + len(UNMATCHED_QUESTIONS) == 30
    return store


def _measure_old(store):
    hits = 0
    total_count = 0
    unmatched_count = 0
    for q, needle in MATCHED_QUESTIONS:
        res = R.recall(store, q, limit=6, mode="keyword", min_score=None, strip_stopwords=False)
        items = res["results"]
        total_count += len(items)
        if any(needle.lower() in r["content"].lower() for r in items):
            hits += 1
    for q in UNMATCHED_QUESTIONS:
        res = R.recall(store, q, limit=6, mode="keyword", min_score=None, strip_stopwords=False)
        items = res["results"]
        total_count += len(items)
        unmatched_count += len(items)
    n_all = len(MATCHED_QUESTIONS) + len(UNMATCHED_QUESTIONS)
    return hits, total_count / n_all, unmatched_count / len(UNMATCHED_QUESTIONS)


def _measure_new(store):
    hits = 0
    total_count = 0
    unmatched_count = 0
    for q, needle in MATCHED_QUESTIONS:
        res = R.recall_for_prompt(store, q, mode="keyword")
        items = res["results"]
        total_count += len(items)
        if any(needle.lower() in r["content"].lower() for r in items):
            hits += 1
    for q in UNMATCHED_QUESTIONS:
        res = R.recall_for_prompt(store, q, mode="keyword")
        items = res["results"]
        total_count += len(items)
        unmatched_count += len(items)
    n_all = len(MATCHED_QUESTIONS) + len(UNMATCHED_QUESTIONS)
    return hits, total_count / n_all, unmatched_count / len(UNMATCHED_QUESTIONS)


def test_recall_benchmark_new_matches_or_beats_old(benchmark_store):
    old_hits, old_avg, old_unmatched = _measure_old(benchmark_store)
    new_hits, new_avg, new_unmatched = _measure_new(benchmark_store)
    print(
        f"\nRECALL BENCHMARK (320 facts, 22 matched, 8 unmatched, min_score={R.DEFAULT_PROMPT_MIN_SCORE}):\n"
        f"  OLD (limit=6, no cut-off): hits={old_hits}/22, avg={old_avg:.2f}, unmatched_avg={old_unmatched:.2f}\n"
        f"  NEW (ceiling=40, cut-off): hits={new_hits}/22, avg={new_avg:.2f}, unmatched_avg={new_unmatched:.2f}"
    )
    assert new_hits >= old_hits
    assert new_hits >= 21
    assert new_unmatched < old_unmatched


def test_small_talk_returns_nothing(benchmark_store):
    for msg in ("thanks", "thank you!", "ok", "okay sounds good", "hello", "hi there", "good morning"):
        res = R.recall_for_prompt(benchmark_store, msg, mode="keyword")
        assert res["results"] == [], f"small talk {msg!r} recalled {res['results']}"
        assert res["rendered"] == ""


def test_safety_ceiling_and_env_overrides(tmp_path, monkeypatch):
    store = open_graph(tmp_path / "data", create=True)
    for i in range(60):
        store.add_observation(f"zephyr calibration note number {i} " + "detail " * 8,
                              importance=8, entity="Zephyr", embed=False)
    monkeypatch.delenv("KARAKOS_RECALL_LIMIT", raising=False)
    monkeypatch.delenv("KARAKOS_RECALL_MAX_CHARS", raising=False)
    res_default = R.recall_for_prompt(store, "zephyr calibration", mode="keyword")
    assert len(res_default["results"]) == 40
    assert len(res_default["rendered"]) <= 12000

    monkeypatch.setenv("KARAKOS_RECALL_LIMIT", "5")
    res_lim = R.recall_for_prompt(store, "zephyr calibration", mode="keyword")
    assert len(res_lim["results"]) == 5

    monkeypatch.setenv("KARAKOS_RECALL_LIMIT", "40")
    monkeypatch.setenv("KARAKOS_RECALL_MAX_CHARS", "350")
    res_chars = R.recall_for_prompt(store, "zephyr calibration", mode="keyword")
    assert 0 < len(res_chars["rendered"]) <= 350
    assert len(res_chars["results"]) < 40

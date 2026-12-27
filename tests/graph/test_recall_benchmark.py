"""The prompt-recall cut-off, measured: 320 invented facts, 30 questions.

22 questions have an answer in the graph and 8 do not. Each question reaches
recall the way the hook gets it, inside the message envelope. `-s` prints the
old-way/new-way table; the asserts are the floor the cut-off must keep.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))  # turn_loop's imports
import turn_loop  # noqa: E402
from lib.graph import recall as R
from lib.graph.store import open_graph

SENDER = "Maya Okafor"

# 32 invented topics, 10 facts each.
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

# (question, text that must be in one recalled fact). Plain wording, chatter,
# paraphrase, a name alone, and "I"/"my".
MATCHED = [
    ("When does the Harbor Ferry leave pier four?", "every thirty minutes"),
    ("what's the feeding ratio for the sourdough again", "one two two"),
    ("At what temperature does the greenhouse heater come on?", "forty five"),
    ("I need a new filter for the heat pump, what size?", "twenty by twenty five"),
    ("What time is the piano lesson on Friday?", "four thirty"),
    ("Which slip is the sailboat moored in?", "twenty seven"),
    ("how do I get into the router settings portal", "198.51.100.1"),
    ("Is the solar inverter still under warranty? How long was it?", "twelve years"),
    ("When is my birthday?", "October fourteenth"),
    ("what does Tomas teach on Wednesdays", "pottery"),
    ("Pumping up the commuter bike, what psi for the back tire?", "fifty five psi"),
    ("remind me of the compost ratio before I head out to the yard", "three parts dry leaves"),
    ("how hot should the espresso machine be", "ninety three Celsius"),
    ("The blueberries look pale. What soil pH do they want?", "four point five"),
    ("What are the farmers market hours?", "eight am until one pm"),
    ("what charge limit do we use on the electric car day to day", "eighty percent"),
    ("We're at the cabin, where is the water shutoff?", "under the porch"),
    ("how deep are the raised beds", "sixteen inches"),
    ("How much does the rain barrel hold?", "fifty five gallons"),
    ("How should I name folders in the photo archive?", "YYYY MM DD"),
    ("when does the plumber come for the kitchen remodel", "March eighth"),
    ("Hey, can you check what the library charges to print a page?", "ten cents"),
]

UNMATCHED = [
    "thanks",
    "ok sounds good",
    f"hi there, good morning!",
    "What is the capital of Kazakhstan?",
    "How do quantum computers factor primes?",
    "Did the orbital telescope detect methane on Europa?",
    "Recommend a medieval chess opening against the Sicilian",
    "Explain macroeconomic inflation volatility in 1978",
]


def envelope(text, sender=SENDER, channel="general"):
    """The prompt exactly as the agent server writes it for the hook."""
    row = {"created_at": "2026-12-20 09:15:00", "channel": channel, "channel_id": "1001",
           "server": "2002", "author": sender, "author_id": "3003", "content": text,
           "attachments": None, "is_bot": False}
    return turn_loop.format_batch([row], lambda raw: "")


def build_store(data_dir):
    store = open_graph(data_dir, create=True)
    with store.write() as conn:
        oid = 0
        for eid, (name, kind, facts) in enumerate(TOPICS, start=1):
            conn.execute(
                "INSERT INTO entities(id, name, name_norm, kind, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')",
                (eid, name, name.lower(), kind))
            for idx, text in enumerate(facts):
                # every other fact leaves its subject's name out, as real ones often do
                if idx % 2 and text.startswith(name + " "):
                    text = text[len(name) + 1:]
                oid += 1
                at = f"2026-12-{(idx % 28) + 1:02d}T12:00:00Z"
                conn.execute(
                    "INSERT INTO observations(id, kind, content, entity_id, importance, "
                    "source, created_at, inserted_at, updated_at) "
                    "VALUES (?, 'fact', ?, ?, 6.0, 'write', ?, ?, ?)",
                    (oid, text, eid, at, at, at))
    assert oid >= 300
    return store


@pytest.fixture(scope="module")
def graph(tmp_path_factory):
    return build_store(tmp_path_factory.mktemp("recall_bench"))


def old_way(store, prompt):
    """What the hook did before: top 6, cut to 2,400 characters."""
    found = R.recall(store, prompt, limit=6, mode="keyword")["results"]
    return R._fit(found, 2400)[0]


def new_way(store, prompt):
    return R.recall_for_prompt(store, prompt)["results"]


def measure(store, way):
    """(right fact present out of 22, mean facts per question, facts returned
    for the 8 questions with no answer, questions of those 8 that got any)."""
    hits = total = noise = noisy = 0
    for question, needle in MATCHED:
        found = way(store, envelope(question))
        total += len(found)
        hits += any(needle.lower() in r["content"].lower() for r in found)
    for question in UNMATCHED:
        found = way(store, envelope(question))
        total += len(found)
        noise += len(found)
        noisy += bool(found)
    return hits, total / (len(MATCHED) + len(UNMATCHED)), noise, noisy


def test_measurement(graph, monkeypatch):
    for name in ("KARAKOS_RECALL_LIMIT", "KARAKOS_RECALL_MAX_CHARS", "KARAKOS_RECALL_HOOK_MODE"):
        monkeypatch.delenv(name, raising=False)
    assert len(MATCHED) == 22 and len(UNMATCHED) == 8
    old, new = measure(graph, old_way), measure(graph, new_way)
    for label, (hits, mean, noise, noisy) in (("old", old), ("new", new)):
        print(f"{label}: right fact {hits}/22, {mean:.2f} facts per question, "
              f"unanswerable: {noisy}/8 got something ({noise / 8:.2f} facts each)")
    assert new[0] >= old[0]
    assert new[0] >= 21          # fixed minimum
    assert new[1] <= 8.0
    assert new[2] <= 6 and new[3] <= 1   # of the 8 with no answer


@pytest.mark.parametrize("message", [
    "thanks", "Thanks so much!", "thank you, that's perfect", "ok", "okay sounds good",
    "great, see you later", "good morning", "hello", "lol nice", "thanks Harbor Ferry",
])
def test_small_talk_recalls_nothing(graph, message):
    if message == "thanks Harbor Ferry":       # not a person: it is about the ferry
        assert new_way(graph, envelope(message))
        return
    out = R.recall_for_prompt(graph, envelope(message))
    assert out["results"] == [] and out["rendered"] == ""


def test_thanking_a_person_by_name_recalls_nothing(graph):
    assert new_way(graph, envelope("thanks Tomas!")) == []
    assert new_way(graph, envelope("what does Tomas teach?"))


def test_the_envelope_is_not_searched(graph):
    """Sender, channel, ids and timestamps are not words anyone asked about."""
    body, senders = R.strip_envelope(envelope("thanks", channel="Harbor Ferry"))
    assert body == "thanks" and senders == [SENDER]
    assert new_way(graph, envelope("thanks", channel="Harbor Ferry")) == []
    two = envelope("hi") + "\n\n" + envelope("ok", sender="Tomas Reyes")
    assert R.strip_envelope(two)[0] == "hi\n\nok"


def test_a_named_guest_brings_their_own_facts(tmp_path):
    """The restaurant matches far better than the guest, whose allergy matters."""
    store = open_graph(tmp_path / "data", create=True)
    store.add_entity("Jonah Park", "person")
    store.add_entity("Bistro Luna", "business")
    store.add_observation("Bistro Luna is closed on Mondays", entity="Bistro Luna", embed=False)
    store.add_observation("Allergic to shellfish", entity="Jonah Park", embed=False, importance=9)
    for i in range(30):
        store.add_observation(f"Ran {i} laps at the track", entity="Jonah Park", embed=False,
                              importance=3)
        store.add_observation(f"unrelated remark {i}", embed=False)
    for said in ("Jonah", "Jonah Park"):
        found = new_way(store, envelope(f"book dinner for {said} at Bistro Luna on Monday"))
        text = [r["content"] for r in found]
        assert text[0] == "Bistro Luna is closed on Mondays"
        assert "Allergic to shellfish" in text
        assert len(found) == 1 + R.NAMED_FACTS         # not all 31 of them
    assert new_way(store, envelope("thanks Jonah!")) == []


def test_every_fact_past_the_cut_up_to_the_ceilings(tmp_path, monkeypatch):
    monkeypatch.delenv("KARAKOS_RECALL_LIMIT", raising=False)
    monkeypatch.delenv("KARAKOS_RECALL_MAX_CHARS", raising=False)
    store = open_graph(tmp_path / "data", create=True)
    for i in range(12):
        store.add_observation(f"calibration note {i}", entity="Zephyr", embed=False)
    assert len(new_way(store, "what about Zephyr?")) == 12          # more than the old 6
    for i in range(12, 60):
        store.add_observation(f"calibration note {i} " + "detail " * 8, entity="Zephyr",
                              embed=False)
    assert len(new_way(store, "what about Zephyr?")) == 40
    for i in range(40):
        store.add_observation(f"Borealis log {i} " + "word " * 200, entity="Borealis",
                              embed=False)
    big = R.recall_for_prompt(store, "what about Borealis?")
    assert len(big["rendered"]) <= 12000 and 0 < len(big["results"]) < 40

    monkeypatch.setenv("KARAKOS_RECALL_LIMIT", "5")
    assert len(new_way(store, "what about Zephyr?")) == 5
    monkeypatch.setenv("KARAKOS_RECALL_LIMIT", "50")                # a set value wins
    assert len(new_way(store, "what about Zephyr?")) == 50
    monkeypatch.setenv("KARAKOS_RECALL_MAX_CHARS", "350")
    short = R.recall_for_prompt(store, "what about Zephyr?")
    assert 0 < len(short["rendered"]) <= 350 and len(short["results"]) < 10


def test_a_small_graph_still_answers(tmp_path):
    """On a new install no word is rare; a fact with every subject word passes."""
    store = open_graph(tmp_path / "data", create=True)
    for i in range(8):
        store.add_observation(f"dinner idea number {i}", embed=False)
    store.add_observation("the bins go out on Monday", embed=False)
    assert len(new_way(store, envelope("what's for dinner tonight?"))) == 8
    assert new_way(store, envelope("thanks, sounds good")) == []
    assert new_way(store, envelope("what is the dinner wine budget?")) == []

# The Night Knock: spec

GOAL:    The viewer knows the forty minutes of facts both sides agree on, and feels how short the
         gap between "gonna find a house" and the shot was. Plays in the case chapter of the story site.
OUTPUT:  HyperFrames, 1920 x 816 (2.35:1, the page's 21:9 slot), 30 fps, silent (the page autoplays it muted).
TIME:    21.8 s x 30 = 654 frames.
LOOK:    The medium is a top-down survey plat of the county at night, drawn in ink on dark paper.
         Ground #0f1b27 (the site's night). Field blocks #13212e with fence lines #233646 at 2 px.
         Gravel road #2b3b4a, 64 px wide. Ink #ffffff for everything read; slate #8a97a3 for labels.
         No accent colour: the one lit kitchen window is plain white, the only filled light in the frame.
         Display: Newsreader 600, clock 112 px, -1% tracking. Lines: Newsreader 400, 46 px.
         Texts and quotes Mateo or Dale actually wrote or said: Courier Prime 400, 40 px.
         Snow: short diagonal streaks, 2 px, white at 30%, drifting down-right at 90 px/s (the storm is a fact).
OBJECTS: Mateo's car: top-down sedan 84 x 40 px, nose in the ditch at 18 deg, two hazard lights blinking.
         Empty farmhouse: outlined square with a pitched roof, every window dark.
         Hendricks farmhouse: same drawing, one kitchen window filled white, porch light drawn as an empty ring.
         Footprints: a dotted trail, 6 px dots every 18 px, drawn from the car to the porch.
         The door: a front door seen straight on, panels, a deadbolt.
MOTION:  Arrivals expo.out 0.5 s; camera push power2.inOut 2.2 s; exits power3.in 0.25 s.
         Trail draws linearly (walking speed is the point). Lines blur in per word, 8 px to 0, 0.07 s apart.
SHOTS:   0.0-3.2   Plat of the road. Car in the ditch, hazards blinking. Mateo's 1:52 text types in by the car.
                   Clock 1:52 a.m. Hands off: the trail starts at the car.
         3.2-8.4   Trail draws past the dark empty house to the Hendricks house; the clock rolls 1:52 to 2:11.
                   Labels: "0.4 miles on foot, 4°F", "Empty house, dark", "Kitchen light on".
         8.6-12.0  Camera pushes into the Hendricks porch (2.2x). Clock 2:11:04. "Dale calls 911." "Porch light out".
         12.0-16.4 Dip cut to the door, straight on, seen from inside. Hold 0.9 s. At 12.9 the shot lands at chest height:
                   two frames of frost-white light at 28%, the door jolts (0.36 s, 16 px decaying), a buckshot pattern
                   (one ragged centre hole, nine pellet holes) is there at once, cracks draw out in 0.16 s, eighteen
                   splinters blow toward the viewer and fall away in 0.7 s. Clock 2:11:47.
                   "One shot, through the closed, deadbolted door." Labels "Chest height", "Deadbolt on".
         16.4-21.8 Plain ground. Clock 2:31. "Deputies arrive..." Dale's words in Courier, held 4 s.
BANNED:  glow, bloom, muzzle flash, the gun itself, blood, any person, anything on the far side of the door; floating decorative particles;
         everything centred; per-element fade-and-slide-up; HUD corner labels; the accent colour.
QA:      2.6 (text typed, hazards on), 7.6 (trail past empty house), 11.3 (push landed, porch label),
         12.95 (impact: holes, cracks, splinters), 14.5 (door line readable, holes held), 20.5 (quote readable, held).

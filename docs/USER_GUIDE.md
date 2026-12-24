# RetoPro user guide

RetoPro is a Blender extension that turns a high-res mesh, such as a sculpt or a scan, into a clean quad mesh.
You can draw strokes on the surface to tell it where edges should run. Then it unwraps the result and bakes the
detail of the high-res mesh into maps.

This guide is for RetoPro 0.1 and Blender 5.3 or later.

Contents

1. What to expect
2. Install, update, remove
3. Quick start
4. The panel
5. The six steps
6. Rings around arms, legs and necks: two halves
7. Getting good results from guides
8. Engine blocked
9. Other problems
10. What RetoPro changes in your file
11. Licence and credits


## 1. What to expect

RetoPro is a **guided remesher, not an anatomy generator**. It does not know what an eye or a mouth is. It makes
an even quad mesh that follows the shape, and it adds edge loops only where you draw them.

Know these limits before you start:

- **Loops are not guaranteed.** A loop needs room: with a radius of less than 3 to 4 quads it often fails. Use
  more quads, or paint Density there. RetoPro warns you before the run and lists the strokes that it could not
  follow after it.
- **One ring gives one loop.** It does not give you the set of nested loops that an eye or a mouth needs for
  animation. Expect to finish such areas by hand.
- **Finer works, coarser is experimental.** Density strokes reliably make quads smaller. A Quad Size above 1, for
  larger quads, may do little.
- **The number of quads is a target.** The result is usually close to it, but not exact.
- **Small separate parts get lost.** Teeth, buttons, rivets and other loose pieces that are only a few quads across
  vanish from the result, with either Surface Type. RetoPro names them in a yellow box, but it cannot keep them.
  Retopologise such parts as objects of their own, or use many more quads.
- **Each Surface Type has its weak side.** Organic rounds off sharp edges and can tear holes into thin parts with a
  sharp rim, such as a plate, a blade or a cape. Hard Surface keeps the edges, but on shapes with many teeth or
  notches, such as a gear, it needs enough quads: with too few it loses edges, can leave holes and misses the number
  of quads that you asked for. The table in step 3 has more.
- **Symmetry X does not always work on scans and rough sculpts.** When the two halves do not match closely enough,
  RetoPro remeshes the whole shape and says so. Loop strokes make this more likely with Hard Surface.
- **It has been tested on computer-made shapes, not on many real sculpts.** Check the result before you build on it.
- **It has been developed and tested only on macOS with Apple Silicon.** **The packages for
  Windows and Linux are untested**: they are built automatically, and nobody has tried them yet. Please report what you
  find.


## 2. Install, update, remove

Download the zip for your system. Do not unpack it. If your browser unpacks downloads by itself, switch that off
or download with another browser.

| System | Package |
|---|---|
| macOS | `retopro-<version>-macos.zip` |
| Windows, 64-bit Intel or AMD | `retopro-<version>-windows-x64.zip` |
| Linux, 64-bit Intel or AMD | `retopro-<version>-linux-x64.zip` |

**Install:** in Blender, open Edit > Preferences > Get Extensions. Open the menu with the small arrow at the top
right, choose "Install from Disk..." and pick the zip. You can also drag the zip into the Blender window.

**Check:** open Edit > Preferences > Add-ons, find RetoPro and open its entry. Click Check. RetoPro has two engines,
one for organic shapes and one for hard surfaces (see Surface Type in step 3), and there is a line for each: "Engine,
Organic" and "Engine, Hard Surface". Both should show a version number. If one does not, read section 8.

**Update:** install the new zip in the same way. It replaces the old version.

**Remove:** choose Uninstall in the menu of the RetoPro entry. Your .blend files keep their meshes and maps.

RetoPro works offline. It sends nothing to anybody.


## 3. Quick start

1. In the 3D Viewport press N and open the RetoPro tab.
2. Select your high-res mesh in Object Mode and click Use Selected. Choose a preset. Click Next.
3. Draw a few strokes: Loop rings around the eyes and the mouth, one Flow line down each limb. Or draw nothing.
   Click Next.
4. Set the number of Quads and click Generate. Look at the result. Change something and click Regenerate until you
   like it. Click Next.
5. Click Auto Unwrap, then Next.
6. Save your .blend file, choose the maps and click Bake. Click Next.
7. Look at the retopo with its maps.


## 4. The panel

The row of six buttons at the top shows the steps. A tick means that a step is complete. Click a button to go back
to a step, and forward again as far as you have been.

A **warning sign** on a step means that its result no longer matches what you changed elsewhere, for example
because you drew another stroke after Generate, or moved the retopo away from the high-res mesh. Open the step to
read what has changed. You can go on, but the old result is used until you run that step again.

When **Next** cannot be used, the reason is written above it.

While RetoPro generates or bakes, a progress bar appears. You can keep looking around in the viewport. Press
**Esc** or click Cancel to stop; the previous result stays as it was. If you enter Edit Mode or switch to another
scene in the meantime, RetoPro waits with the result until you are back.


## 5. The six steps

### Step 1: Source

Pick the high-res mesh with Use Selected or in the field. **RetoPro never changes this mesh.** Its modifiers count
as you see them in the viewport; a Multires modifier is read at its highest level.

**Check Mesh** looks for holes, non-manifold edges (more than two faces share an edge), flipped faces and loose
pieces. You can go on in spite of these problems, but results are better without them. An opening that you want, such
as a neck, is listed too; leave it as it is.

**Fix** repairs a hidden copy and gives that copy to the engine. Your strokes and maps still use the original.

| Method | What it does |
|---|---|
| Automatic | cleans, and uses voxels only if that was not enough. Voxels close all openings: if you need them, choose Clean |
| Clean | joins double vertices, removes broken faces, fixes normals, closes small holes |
| Voxel | rebuilds the surface from small cubes. Repairs nearly everything, but closes all openings and rounds off detail smaller than a voxel |

"Remove Small Pieces" leaves tiny loose parts out of the copy. Switch it off to keep teeth, buttons or rivets **in
the copy**. That alone does not bring them into the retopo: a piece that is only a few quads across vanishes from
the result at the usual quad counts, whatever this switch says. Retopologise teeth, buttons and rivets as separate
objects (pick each one as the source in turn), or ask for many more quads.

If you edit the source after Fix, the copy is out of date. Click Fix Again, or Discard Fix to use the original.

The **preset** sets four values of the Generate step: the Surface Type, which decides which of RetoPro's two
engines makes the mesh, and three values of that engine. You can change them there.

| Preset | For |
|---|---|
| Custom | your own values: choosing it changes nothing. A new scene starts here, with neutral values. To bring one setting back, right-click it and choose Reset to Default Value |
| Organic | characters and creatures: the Organic engine, with more small quads where the surface is curved |
| Hard Surface | objects with sharp edges: the Hard Surface engine, with more even quads, and edges stay sharp from a smaller angle on |

### Step 2: Guides

You can skip this step. Choose a marker, click Draw, and draw on the surface. Click Finish when you are done.
If the button says **Continue** instead of Draw, drawing was interrupted, for example by undoing too far. Click
Continue to go on, or Finish to get your brush and tool settings back.

| Marker | Colour | Effect |
|---|---|---|
| Flow | blue | edges run along the stroke |
| Loop | red | an edge loop lies on the stroke |
| Density | green | the quads under the stroke get smaller |
| Seam | yellow | the UV map is cut here. Does not change the mesh |

While you draw:

- Hold **Ctrl** to erase and **Shift** to smooth a stroke. The Erase button does the same as Ctrl. The eraser also
  cuts strokes that are hidden behind the mesh.
- Ctrl Z (Cmd Z on a Mac) undoes the last stroke.
- You do not have to close a ring exactly. Ends that nearly meet are joined.
- Pen pressure has no effect, so a light hand does not make weak guides.

Settings:

- **Strength** (Flow, Loop): how strongly the next strokes pull the edges.
- **Influence** (Flow, Loop): how far the next strokes reach, in quads.
- **Quad Size** (Density): 0.5 makes quads with half the edge length. Above 1 is experimental.
- **Brush Radius** (Density): the area that you paint is the area that changes.
- **Mirror X**: copies the strokes to the other side of the object's own X axis. This does not make the mesh
  symmetric. For that, use Symmetry X in step 3.

The settings apply to strokes that you draw afterwards. The eye buttons hide a type of stroke from view; hidden
strokes still count. The strokes are saved in the .blend file.

### Step 3: Generate

- **Surface Type**: what kind of shape your high-res mesh is. RetoPro has two engines, one for each kind, and this
  switch chooses the one that makes the mesh. See "Organic or Hard Surface" below.
- **Quads**: how many faces the whole result should have.
- **Adaptive Density**: how much smaller quads get on curved areas. 0 gives the same size everywhere.
- **Sharp Edges**: edges with a larger angle than this stay sharp. 180 degrees switches it off. Low values, such
  as 30 degrees, make results worse, even on a cube.
- **Guide Strength**: strength of all Flow and Loop strokes together. 0 ignores them.
- **Symmetry X**: remeshes one half and mirrors it. Works best when the source is symmetric too. The half on the
  positive X side is used. Strokes on the other half count as well: RetoPro mirrors them.
- **Keep Openings**: leaves eye sockets, sleeves and the like open. When it is off, small openings are closed.
- **Advanced**: Stretch lets quads get longer along flat directions. Engine switches to QuadriFlow, the remesher
  that is built into Blender. QuadriFlow **ignores your strokes** and gives a slightly different result each time.

The result is a new object, `<name>_retopo`. Regenerate replaces its mesh. If you have edited the retopo or its UVs
by hand, or given it materials, weights, shape keys, paint, creases or sharp edges, RetoPro asks first. If you work
on the retopo while a run is going on (its shape, its UVs, weights or materials), your version is kept as
`<name>_retopo_before` (hidden and not rendered; the message names it) and the new result takes its place. To keep
a version, duplicate the object: RetoPro never touches the duplicate.

The retopo lies exactly on the high-res mesh. You can move, turn or scale **both together**. If you move only one
of them, for example to look at them side by side, put it back before you bake: the Generate step shows "The
source or the retopo was moved, turned or scaled on its own", and Bake asks before it starts, because new maps
would be wrong. Maps that are already baked stay right: they belong to the UV map, not to the place.

Below the button you see the number of quads, the number of **poles** (inner vertices where other than four edges
meet) and the strokes that were not followed. Those strokes turn magenta in the viewport. Section 7 has advice.

A **red box** means that a large part of the surface is missing from the result. A **yellow box** means that a
smaller part is missing, that there are new holes, or that QuadriFlow has closed openings of your mesh. Look at the
mesh before you go on. Running Fix in step 1, or asking for more quads, often helps. It does not help for small
loose parts such as teeth or buttons: see "Small separate parts are missing" in section 9.

A stroke that does not lie on the mesh any more, because you sculpted after you drew it or drew past the edge, is
listed as "not followed: too far from the surface". Draw it again. For Seam and Loop strokes step 4 says the same
when they cannot be cut.

#### Organic or Hard Surface

| Surface Type | Use it for | What it does |
|---|---|---|
| **Organic** | faces, heads, bodies, creatures and other sculpts | soft shapes with flowing edge loops. It does not keep sharp edges: the result seldom has an edge that runs along one |
| **Hard Surface** | machine parts, weapons, furniture, buildings | sharp edges stay sharp: the result has edges that run along them. On soft shapes its edge flow is usually less pleasing |

What each one is weak at:

| Surface Type | Weak at | What you can do |
|---|---|---|
| **Organic** | **sharp edges**: they come out rounded, with no edge running along them. **Thin parts with a sharp rim** (a plate, a blade, a cape, fins): the result can have holes there; RetoPro warns when it does | use Hard Surface for such a mesh, or split it and remesh the thin parts on their own |
| **Hard Surface** | **parts with many teeth or notches** (a gear, a grille) when there are too few quads for them: edges are lost, there can be holes, and the number of quads can be a third off. Soft shapes get a less pleasing edge flow | ask for more quads and compare (a gear with 12 teeth came out well from about 3,000), or simplify the teeth before you remesh |
| both | **small separate parts** (teeth, buttons, rivets) vanish. **Symmetry X** is often dropped on scans and rough sculpts, and RetoPro then remeshes the whole shape | remesh small parts as objects of their own. When symmetry is dropped, the result is still complete but not exactly symmetric; making the source symmetric first (Sculpt Mode: Symmetrize) can help, but does not always |

For a shape that is both, such as a character in armour, try both and compare. Duplicate the first retopo to keep
it, because Generate replaces it.

- The **preset** of step 1 sets the switch: Organic and Hard Surface choose the engine of the same name. When you
  flip the switch yourself, the preset becomes Custom and all other values stay as they are.
- RetoPro **never uses the other engine on its own**. Below the numbers of the result, a line says which engine
  made it: "Made by the Organic engine" or "Made by the Hard Surface engine".
- When you flip the switch after a result was made, RetoPro shows "Surface Type changed since this result.
  Regenerate to use it". The result is still the one of the other engine until you click Regenerate. Flip the
  switch back and the notice goes away.
- The switch is hidden while Engine, under Advanced, is set to QuadriFlow. QuadriFlow is neither of the two.

**If the engine of the chosen Surface Type cannot run**, Generate does not start, and the panel says which engine it
is and why: it is missing from the package, the system refused to start it, or it does not fit this version of the
addon. RetoPro does not quietly take the other engine instead. You can:

- switch Surface Type to the other engine, when the panel offers it (it does so only if that engine works),
- repair the cause: reinstall RetoPro when an engine is missing or does not fit, or read section 8 when the system
  refused to start it,
- or click Use QuadriFlow, which ignores your strokes.

### Step 4: UVs

**Auto Unwrap** makes a UV map named RetoProUV.

- Cut at Seam Strokes, Cut at Loop Strokes: your strokes become seams. RetoPro adds more seams where the surface
  needs them.
- Align to Flow Strokes: turns the UV islands so that your Flow strokes run vertically.
- Seams that you marked yourself in Edit Mode are kept.
- A stroke that could not be cut is counted on the screen, with the reason: the retopo has no edges there, or the
  stroke is too far from the surface.

**Use My UVs** uses a UV map that you made on the retopo. RetoPro tells you about overlapping or flipped faces but
does not stop you, because mirrored UVs can be intended. Your own maps are never changed by Auto Unwrap. That
includes RetoProUV once you have edited it by hand: before **Unwrap Again** replaces it, your version is copied to
a map named "RetoProUV edited", and Use My UVs accepts an edited RetoProUV as yours. Generate, however, makes a new
mesh without your maps.

Auto Unwrap blocks Blender while it works: roughly a second per 1,000 quads, so a minute or more above 50,000
quads. It cannot be cancelled, so save first.

**Checker** shows a test pattern. Squares of the same size mean even UVs.

### Step 5: Bake

| Map | Content |
|---|---|
| Normal | surface detail for shading |
| Height | distance between the retopo and the high-res mesh, for displacement |
| Ambient Occlusion | soft shadows in creases |
| Colour | base colour from the material or the colour attribute of the high-res mesh |

- The maps go into the folder `retopro_maps` next to your .blend file. So **save the file first**, or choose
  another folder.
- **Convention**: OpenGL for Blender, Unity and Maya; DirectX for Unreal Engine.
- **Height Format**: EXR stores the real distance. PNG stores it scaled to a range from 0 to 1; the scale is in
  the file `<name>_retopo_bake.json` next to the maps.
- **Cage**: how far the bake looks outside and inside the retopo. Automatic is right most of the time. If detail
  is missing, choose Manual and raise Extrusion. If parts that lie close together, such as fingers, leave marks on
  each other, lower it.
- **Resolution**: 4096 needs about 7 GB of memory, and 8192 about 20 GB and much more time.
- You can bake maps one after another. Maps from an earlier bake stay, as long as both meshes, the UV map and the
  shading of the retopo are the same and the two lie on each other as before. A colour map stays only while the
  colours of the high-res mesh are the same.
- A bake never replaces the maps of **another** retopo. If a backup copy or a renamed retopo in this file still
  uses files with the same names, RetoPro says "The maps of '...' have the same file names": choose another folder.
- **Bake again** after you change the retopo, its UVs or the high-res mesh, after you change the shading of the retopo
  (Shade Flat, sharp edges), and after you repaint the high-res mesh: a normal map fits only the shading it was baked
  with. RetoPro shows a notice for each of these.
- If most of the map finds no high-res surface, the retopo does not lie on the high-res mesh. RetoPro then keeps
  earlier maps that were good, and files that it did not bake for this retopo, and tells you. Put the retopo back
  and bake again; to replace the earlier maps all the same, delete them or choose another folder. With a cage that you set by hand (Cage:
  Manual) the maps are saved all the same, with a warning: there the cage may simply be too tight.
- A painted mesh whose material does not use the paint gives a plain colour map. RetoPro says so after the bake:
  connect the colour attribute to Base Color, or remove the material.
- Baking uses the processor, not the graphics card.
- For the Colour map, **save textures that you painted in Blender** before you bake. Paint that was never saved to an
  image file is missing from the map, and RetoPro names those images after the bake. A texture whose file cannot be
  found comes out magenta, and RetoPro names it too.

### Step 6: Done

Switch between Normal Map, Displacement and Plain to compare. Normal map and displacement are never shown
together, because the detail would count twice. The displacement preview subdivides the mesh, so it is heavier; the
extra faces go away when you leave this step.

**In this step, and in step 4, the high-res mesh is hidden**, and here the viewport shows Material Preview. This
stays so when you save the file in this step. To see the high-res mesh again, go back a step or click Start Over,
or use the eye icon in the Outliner.

**Open Folder** shows the maps. **Start Over** goes back to step 1 for another mesh. It keeps the retopo, the strokes
and the map files. The strokes and the retopo are deleted only if you tick "Delete retopo and guides"; map files are
never deleted.


## 6. Rings around arms, legs and necks: two halves

You can only draw on the side of the surface that you see. So a ring around a limb takes two strokes:

1. Choose Loop (or Seam) and draw the front half, from one edge of the limb to the other.
2. Turn the view to the other side, without clicking Finish.
3. Draw the back half. Start close to one end of the first half and stop close to the other end.

RetoPro joins the two halves into one closed ring. The ends may leave a small gap or overlap a little, and it does
not matter in which direction you draw. In the viewport you still see two strokes.

If the ring does not close:

- Raise **Ring Close Gap**, below the marker settings for Loop and Seam. It is the widest gap that RetoPro closes
  between two halves, compared with the size of the whole model: 0.25 means 25%. Raise it when halves stay separate,
  which happens most on thick limbs and when you draw from far away. Lower it when strokes that you meant to keep
  separate are joined; at 0, RetoPro never joins two strokes.
- Or bring the ends closer together, for example by zooming in before you draw. However high the slider is, a gap may
  be at most about 60% of the length of the shorter half.
- Let the halves meet at about the same height, so that one continues the other. Strokes that meet at a sharp
  corner stay separate.
- Three or more pieces work as well.

If the ring lies across the middle of a symmetric model, such as a mouth, draw it evenly around the centre, or draw
only the half on one side, up to the middle, with Mirror X on. A ring that crosses the middle off-centre cannot be
mirrored, and RetoPro warns you.


## 7. Getting good results from guides

- **Few strokes work best.** Rings at the eyes and the mouth and one line down each limb are a good start. Let the
  engine do the rest.
- **Draw long, calm strokes.** Short or shaky ones say little about direction.
- **Follow the shape.** A line that runs against the natural direction of the form costs extra poles.
- **Do not cross Flow and Loop strokes at a slant.** Edges can only run along a stroke or straight across it.
- **Begin without guides.** Look at the plain result, then draw where it is wrong.

When a stroke was not followed, the screen says why:

| Reason | What to do |
|---|---|
| too few quads there | the ring or line is too small for this number of quads. Use more quads, paint Density there, or draw it larger |
| crossed by another stroke | the two meet at a slant. Remove one, or make them parallel or square to each other |
| too far from the surface | the stroke does not lie on the mesh. Draw it again |
| strength is 0 | Guide Strength in step 3 is 0: raise it. Or the stroke was drawn with Strength 0: draw it again with more |
| on the mirrored side | with Symmetry X, a stroke on the other half already lies in the same place, and that one was used |
| (no reason) | the shape did not allow it. Try more Guide Strength or Influence, or move the stroke a little |


## 8. Engine blocked

RetoPro uses two small programs of its own, the engines: `retopro-engine` for the Surface Type Organic and
`retopro-engine-hard` for Hard Surface (on Windows with `.exe` at the end). Your system may refuse to start them,
because they are not signed by a developer that the system knows. RetoPro then says "The system refused to start the
Organic engine", or "... the Hard Surface engine".

Allow the engines only if you downloaded RetoPro from its official page. This is where Blender keeps them, unless
you installed into another repository:

    macOS    ~/Library/Application Support/Blender/5.3/extensions/user_default/retopro/bin/macos/
    Windows  %APPDATA%\Blender Foundation\Blender\5.3\extensions\user_default\retopro\bin\windows-x64\
    Linux    ~/.config/blender/5.3/extensions/user_default/retopro/bin/linux-x64/

("5.3" is your Blender version.)

Your system decides about each program on its own. Do the steps below for the engine that the message names, and
again for the other one when you get to use it. In RetoPro's preferences, Check shows the state of both.

### macOS (Gatekeeper)

You may see a message like "retopro-engine Not Opened. Apple could not verify that it is free of malware", or
"cannot be opened because the developer cannot be verified". For the Hard Surface engine the name is
retopro-engine-hard.

1. Click **Done**, or Cancel on older systems. Do **not** click Move to Trash.
2. Open System Settings > Privacy & Security and scroll down to Security. There is a line about retopro-engine or
   retopro-engine-hard. Click **Open Anyway** and confirm. macOS may ask for your password.
3. Go back to Blender and click **Try Again** in the Generate step. If macOS asks once more, click Open.

If there is no such line, click Try Again in Blender and look there again soon afterwards. macOS shows the line only
for a program that it has just stopped.

If that does not help, remove the download mark from the engines. Open the Terminal, paste this as one line and press
Return. It names the folder, so it covers both:

    xattr -d -r com.apple.quarantine ~/Library/"Application Support"/Blender/5.3/extensions/user_default/retopro/bin/macos

"No such xattr" means that the mark was not the reason. Then check that you have a package for your Mac: a package
that was built on an Apple Silicon Mac for testing may not run on an Intel Mac.

### Windows (SmartScreen, Smart App Control, antivirus)

- **"Windows protected your PC"** (SmartScreen): click **More info**, then **Run anyway**. Go back to Blender and
  click **Try Again**.
- **No "Run anyway", or no message at all**: open the folder above, right-click `retopro-engine.exe` (for the Hard
  Surface engine: `retopro-engine-hard.exe`), choose Properties, tick **Unblock** at the bottom of the General tab
  and click OK. Then click Try Again.
- **The file is gone**: your antivirus program has probably removed it. Restore it there, in Windows Security under
  Virus & threat protection > Protection history, and allow it. Or install RetoPro again after you have allowed it.
- **Smart App Control** (Windows 11) blocks unsigned programs and has no exception for a single one. You would have
  to switch it off for the whole computer, in Windows Security > App & browser control. We do not advise that just
  for RetoPro: use QuadriFlow instead, see below.

### Linux

- The folder may be on a drive that does not allow programs (mount option `noexec`). Move the Blender extensions to
  another drive.
- Start the engine in a terminal to see the reason: go to the folder above and run `./retopro-engine --version`, or
  `./retopro-engine-hard --version`. A message about GLIBC means that your system is older than the engine supports.

### If nothing helps

If only one of the two engines is blocked, you can switch **Surface Type** to the other one. The result is then made
for the other kind of shape; see "Organic or Hard Surface" in step 3.

Or click **Use QuadriFlow**. It is part of Blender and always starts. It ignores your strokes, but Seam and Loop strokes
still cut the UV map, and all later steps work as usual. On a computer that your company or school manages, ask the
administrator.


## 9. Other problems

| Message or problem | What to do |
|---|---|
| "This package has no RetoPro engine for your system" | you installed the package for another system. Install the right one |
| "This package has no Organic engine for your system", or "... no Hard Surface engine ..." | one of the two engines is missing from the installation. Reinstall RetoPro from the zip for your system. Until then, switch Surface Type to the other engine if the message offers it |
| "The Organic engine does not match this version of the addon", or "The Hard Surface engine ..." | reinstall RetoPro, then restart Blender |
| "The Organic engine of this package is another program", or "The Hard Surface engine ..." | the file is not the engine that its name says, so RetoPro does not run it. Reinstall RetoPro from the official zip |
| "Surface Type changed since this result. Regenerate to use it" | the result was made by the other engine. Click Regenerate, or flip the switch back |
| "The source changed after Fix" | click Fix Again or Discard Fix in step 1 |
| "... has your own changes, and the retopo already has 8 UV maps" | Blender allows 8 UV maps, so there is no room to keep your version of RetoProUV. Remove a map that you do not need, then unwrap again |
| "Save the file or choose a folder" | save the .blend file, or set another folder in step 5 |
| Buttons are grey | switch to Object Mode. The tooltip gives the reason |
| The engine crashed | Blender is not affected. Run Fix in step 1 and try again |
| Too many poles | use fewer strokes, lower Guide Strength or Adaptive Density |
| Far too few or too many quads | change Quads and run again. Strong density painting makes the number harder to hit |
| Holes in the result | switch Keep Openings off, or run Fix |
| Small separate parts are missing (teeth, buttons, rivets) | both engines lose pieces that are only a few quads across, and "Remove Small Pieces" does not change that. Remesh each such part as its own source, or use many more quads |
| My high-res mesh has disappeared | steps 4 and 6 hide it, also in a file that was saved there. Go back a step, click Start Over, or use the eye icon in the Outliner |
| "The source or the retopo was moved, turned or scaled on its own" | one of the two was moved without the other, so they no longer lie on each other. Put it back (Undo, or move it by the same amount). Without baked maps you can also click Regenerate |
| "The source is not in this scene" | the settings were copied from another scene of the file. Pick a mesh of this scene |
| "The source is no longer a mesh" | the high-res object was converted to another kind of object. Pick a mesh |
| The normal map looks inside out in another program | change Convention to the other value and bake again |
| Baked detail is cut off or missing | see Cage in step 5 |
| "No ray reached the source. Check the cage distance" | the retopo and the high-res mesh do not lie on each other, or the cage is too small. See Cage in step 5 |
| "... is linked from another file. Make it local first" | the bake needs objects of this file. Use Object > Relations > Make Local, or make a library override |
| "... is no longer a mesh. Generate again to make a new retopo" | the retopo was converted to another kind of object. Generate makes a new one and leaves the converted object alone |

When you report a problem, please add the version number, your system, the message, and the text of Blender's system
console. (Windows: Window > Toggle System Console. macOS and Linux: start Blender from a terminal.)


## 10. What RetoPro changes in your file

RetoPro adds objects and never edits yours. The only thing it changes on your high-res mesh is whether you see
it: steps 4 and 6 hide it in the viewport (the eye icon in the Outliner), and going back shows it again.

| Object or data | What it is |
|---|---|
| `<name>_retopo` | the result. Yours to edit |
| `<name>_retopro_guides` | your strokes, a Grease Pencil object |
| `<name>_retopro_fixed` | the hidden copy made by Fix. Start Over removes it |
| `<name>_retopo_before` | made only when you worked on the retopo while Generate was running: your version of it, hidden and not rendered. Yours to keep or delete |
| `RetoProUV edited` | made only when Unwrap Again replaced a RetoProUV that you had edited: your version of the map |
| `RetoProUV` | the UV map made by Auto Unwrap |
| `<name>_retopo_preview` | the material that shows the maps |

Files are written only to the map folder that you chose, and temporarily to Blender's temporary folder. Your Blender
preferences are not changed.

To render the retopo in another scene or program, take `<name>_retopo` and the map files.


## 11. Licence and credits

RetoPro is free software under the GNU General Public License, version 3 or later. What you make with it is yours.

Both engines are based on AutoRemesher by Jeremy Hu and use meshoptimizer, Eigen and oneTBB. The notices of all
authors are in THIRD_PARTY_NOTICES.txt. In Blender, open Edit > Preferences > Add-ons > RetoPro and click Open next to
"Third-Party Notices".

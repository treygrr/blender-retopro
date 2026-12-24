# Hands-on checklist

For the project owner's first session in a real Blender window (PLAN section 5, phase 6). No headless test
can cover these. Written by the independent verifier on 2026-12-23; in the order of the wizard screens.

- [ ] Install: use dist/retopro-0.1.0-macos.zip (rebuilt on 2026-12-24 at 09:04 after the review, with the final engines; rebuild it with tools/build_extension.py after any later engine change). Install by drag and drop and by Install from Disk, then watch for a macOS security prompt for each of the two engines and whether trying again works after allowing it.
- [ ] Preferences: press Check. Both lines (Organic and Hard Surface) should be OK, and the Third-Party Notices and User Guide buttons should open.
- [ ] Panel: open the RetoPro tab in the sidebar. Check the step icons, texts at a narrow sidebar width, the tooltips on grey buttons that explain why they are grey, and Back and Next.
- [ ] Source: use the field, the eyedropper and Use Selected. Run Check Mesh, then Fix with Clean and with Voxel on a damaged sculpt, and discard the fixed copy.
- [ ] Source: change the preset and confirm that the Surface Type switch on the Generate screen follows it.
- [ ] Guides: press Draw. The marker should appear at once and strokes should stick to the surface. Try mouse and tablet, all four marker types and colours, and confirm that pen pressure changes nothing.
- [ ] Guides: hold Ctrl to erase and Shift to smooth, use the Erase button, and check whether strokes hidden behind the mesh are cut, as the note says.
- [ ] Guides: undo and redo while drawing, also further back than the first stroke. The panel should offer Continue. Leave draw mode with Tab, then Continue and Finish; your own tool and brush settings should come back.
- [ ] Guides: draw a ring in two halves from front and back and see whether they join. Change the ring gap, strength, influence, and the density and its radius.
- [ ] Guides: use Mirror X, draw a loop across the mirror plane off-centre and look for the warning. Use the eye buttons, the stroke counts, Clear for one type and Clear All.
- [ ] Generate: look at the Surface Type switch. Flip it by hand: the preset should become Custom, and an existing result should show the note that Surface Type changed.
- [ ] Generate: run one organic sculpt with Organic and one mechanical part with Hard Surface, and judge edge flow and sharp edges by eye. Then run the mechanical part with Organic to see the difference.
- [ ] Generate: turn on symmetry for a real symmetric sculpt. It is dropped on some meshes; check that the message is clear enough.
- [ ] Generate: during a run, orbit the view (it should stay smooth), watch the progress bar, and cancel once with Esc and once with the Cancel button.
- [ ] Generate: during a run, enter Edit Mode, switch scene, load another file and close a window. The result should wait or the job should stop cleanly.
- [ ] Generate: regenerate over a result you edited by hand and read the replace dialog. Check the wire overlay, the highlighting of strokes that were not followed, and the coloured warning boxes.
- [ ] Generate: try a mesh with small separate parts (teeth, buttons, eyes) and check whether missing parts are reported clearly.
- [ ] Generate: rename the Hard Surface engine in the installed copy, not in the project. The screen should say it is missing, offer a way on, and never quietly use Organic. Try the QuadriFlow button too.
- [ ] UVs: press Auto Unwrap on a real result and note how long Blender is blocked. Toggle the checker, look for stretching, and compare seam strokes with the cuts. Then try Use My UVs with your own unwrap.
- [ ] Bake: save the file first, and also try with an unsaved file. Choose a folder with the picker, bake all maps, watch the progress per map, and cancel once with Esc.
- [ ] Done: switch between the preview modes in Material Preview, change the displacement levels, toggle colour and AO, look for baking errors at edges, and press Open Folder.
- [ ] Done: press Start Over with and without deleting the retopo and guides. The high-res mesh and the baked files must remain.
- [ ] Session: save, close and reopen the file halfway through the wizard. Undo after Generate, after Unwrap and after Bake. Afterwards confirm that the original mesh, viewport shading and preferences are as they were.

import mimetypes
import os
import re
import sys
import tempfile
from contextlib import contextmanager
from io import BytesIO, IOBase, TextIOWrapper
from pathlib import Path
from shutil import copyfileobj
from typing import override

import rpycdec
import wx
import wx.media
import wx.stc
from wx import xrc

import rpa
import wx_misc

# prepare matchers for mimetype strings (eg mime_match["audio"] matches audio/*)
mime_match = { k: re.compile(f"^{k}\\/").match for k in [ "audio", "image", "video", "text" ]}

# archive extension wildcard for FileDialog
rpa_wildcard = ";".join("*" + ext for ext in rpa.archive_handlers.exts.keys())

def resource_path(relative_path):
    """Return absolute path to resource, works for dev and PyInstaller one-file."""
    if getattr(sys, 'frozen', False):
        # running in a PyInstaller bundle
        base_path = sys._MEIPASS
    else:
        # running in normal (dev) mode
        base_path = os.path.abspath(".")

    return os.path.join(base_path, relative_path)


class MyApp(wx.App):
    @override
    def OnInit(self):
        self.arcfile: IOBase = None
        self.arc: RPAWrapper = None
        
        self.cleanup: function = None # Used to remove temporary files of previously displayed content

        self.res = xrc.XmlResource(resource_path("rpaviewer.xrc"))
        self.frame: wx.Frame = self.res.LoadFrame(None, "MainFrame")
        self.tree: wx.TreeCtrl = xrc.XRCCTRL(self.frame, "ArcTreeCtrl")
        self.content_panel: wx.Panel = xrc.XRCCTRL(self.frame, "ContentPanel")
        self.content_sizer: wx.Sizer = self.content_panel.GetSizer()

        self.Bind(wx.EVT_MENU, self.OnOpenArchive, id=xrc.XRCID("mi_open"))
        self.Bind(wx.EVT_MENU, self.OnExportAll, id=xrc.XRCID("mi_export"))
        self.Bind(wx.EVT_MENU, self.OnCloseArchive, id=xrc.XRCID("mi_close"))

        self.frame.Show()
        return True
    
    @override
    def OnExit(self):
        self.try_clean_up()
        return 0
    
    def OnOpenArchive(self, event: wx.CommandEvent):
        self.OnCloseArchive(event)
        path: str
        with wx.FileDialog(None, "Open Achive...", wildcard=f"Ren'Py archives ({rpa_wildcard})|{rpa_wildcard}|All files (*.*)|*.*", style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as dia:
            if dia.ShowModal() == wx.ID_OK:
                path = dia.GetPath()
            else: return
        self.arcfile = open(path, "rb")
        self.arc = RPAWrapper(self.arcfile, Path(path).suffix)
        self.build_tree_from_nodes(Path(path).name, self.arc.get_nested_index())

    def OnExportAll(self, _: wx.Event):
        if self.arcfile is None or self.arcfile.closed:
            wx.MessageBox("No archive to export.", style=wx.ICON_ERROR)
            return

        path: str
        with wx.DirDialog(None, "Export All...") as dia:
            if dia.ShowModal() == wx.ID_OK:
                path = dia.GetPath()
                print(f"Selected: {path}")
            else: return

        # when dir is not empty, ask if files should be overwritten
        overwrite = False
        if any(Path(path).iterdir()):
            with wx.MessageDialog(self.frame, "Selected directory is not empty. Should existing files be overwritten?", style=wx.YES_NO | wx.CANCEL | wx.ICON_WARNING) as dia:
                result = dia.ShowModal()
                if result == wx.ID_CANCEL: return
                elif result == wx.ID_YES: overwrite = True
                elif result == wx.ID_NO: overwrite = False
        
        # do a breadth-first tree iteration to create directories and files
        def _iter(node: dict, cd: Path):
            for k, v in node.items():
                if type(v) is dict: # v is dict <=> k is a directory
                    new_dir: Path = cd / k
                    try:
                        os.mkdir(new_dir.as_posix())
                    except FileExistsError: pass
                    _iter(v, new_dir)
                elif type(v) is str: # v is str <=> k is a file
                    outpath: Path = cd / k
                    if outpath.exists() and not overwrite: continue
                    with open(outpath.as_posix(), "wb+") as dst:
                        with self.arc.open_ctx(v) as src:
                            copyfileobj(src, dst)
                else:
                    raise ValueError("Invalid index tree")
        _iter(self.arc.get_nested_index(), Path(path))

        wx.MessageBox(f"Successfully exported archive contents to {path}.", style=wx.ICON_INFORMATION)


    def OnCloseArchive(self, event: wx.CommandEvent):
        self.tree.DeleteAllItems()
        self.content_panel.DestroyChildren()
        if self.arc is not None: self.arc.close()
        if self.arcfile is not None: self.arcfile.close()

    def try_clean_up(self):
        if self.cleanup is not None: self.cleanup()
        self.cleanup = None
    
    def build_tree_from_nodes(self, root_label: str, root_node: dict):
        root = self.tree.AddRoot(root_label)
        def _add(parent_item: wx.TreeItemId, node: dict):
            for k, v in node.items():
                if type(v) is dict:
                    item = self.tree.AppendItem(parent_item, k)
                    _add(item, v)
                elif type(v) is str:
                    item = self.tree.AppendItem(parent_item, k, data=v)
        _add(root, root_node)
        self.tree.Bind(wx.EVT_TREE_SEL_CHANGED, self.OnTreeItemSelected)
        self.tree.Bind(wx.EVT_TREE_ITEM_MENU, self.OnTreeItemContext)
        self.tree.Expand(root)

    def OnTreeItemContext(self, event: wx.TreeEvent):
        pos = event.GetPoint()
        item = event.GetItem()
        itemdata = self.tree.GetItemData(item)

        # Only show context menu for items w/o data (ie normal files)
        if itemdata is None: return

        menu = wx.Menu()
        mi_export = menu.Append(wx.ID_ANY, "Export")
        def OnExport(event: wx.CommandEvent):
            arcpath = self.tree.GetItemData(item)
            outpath: str
            with wx.FileDialog(None, "Export File...", defaultFile=Path(arcpath).name, wildcard="All files (*.*)|*.*", style=wx.FD_SAVE) as dia:
                if dia.ShowModal() == wx.ID_OK:
                    outpath = dia.GetPath()
                else: return
            with open(outpath, "wb+") as dst:
                with self.arc.open_ctx(arcpath) as src:
                    copyfileobj(src, dst)
            wx.MessageBox(f"Successfully exported {arcpath} to {outpath}.", style=wx.ICON_INFORMATION)
        menu.Bind(wx.EVT_MENU, OnExport, mi_export)
        self.tree.PopupMenu(menu, pos)
        menu.Destroy()

    def OnTreeItemSelected(self, event: wx.TreeEvent):
        """
        Displays the selected tree item's content in `content_panel`
        """
        item = event.GetItem()
        path = self.tree.GetItemData(item)
        if path is None: return
        ext = Path(path).suffix
        mime, _ = mimetypes.guess_type(path)
        mime = mime or ""

        self.try_clean_up()
        self.content_panel.DestroyChildren()

        if any(mime_match[mime_category](mime) for mime_category in [ "audio", "image", "video" ]):
            is_image = bool(mime_match["image"](mime))
            mediactrl: wx.media.MediaCtrl = None
            try:
                mediactrl = wx.media.MediaCtrl(self.content_panel)
            except Exception as e:
                self._set_display_content_error(f"Failed to initialize media player: {type(e).__name__}!")
                return

            self.content_sizer.Add(mediactrl, flag=wx.EXPAND)
            self.content_sizer.Layout()
            if not is_image: mediactrl.ShowPlayerControls()
            should_loop = is_image # By default, enable looping for images only
            # mediactrl.Bind(wx.media.EVT_MEDIA_LOADED, lambda _: print("loaded") or mediactrl.Play()) # this never fires for some reason
            wx_misc.BindOnce(mediactrl, wx.media.EVT_MEDIA_STOP, lambda _: mediactrl.Play())
            def OnFinished(_):
                if should_loop:
                    try: mediactrl.Play()
                    except: pass
            mediactrl.Bind(wx.media.EVT_MEDIA_FINISHED, OnFinished)

            tempname = self.arc.write_to_temp(path)
            mediactrl.Load(tempname)
            def media_cleanup():
                try:
                    mediactrl.Unbind(wx.media.EVT_MEDIA_STOP)
                    mediactrl.Stop()
                    mediactrl.Destroy()
                except: pass
                os.remove(tempname)
            self.cleanup = media_cleanup

        elif ext == ".rpy" or ext == ".rpym":
            self._set_display_content_text(arcpath=path, syntax_highlighting="rpy")
        elif ext == ".rpyc" or ext == ".rpymc":
            tempname = self.arc.write_to_temp(path)
            outname = Path(tempname).with_suffix(ext[:-1]).as_posix()

            try:
                rpycdec.decompile(tempname)
                self._set_display_content_text(hostpath=outname, syntax_highlighting="rpy")
            except Exception as e:
                self._set_display_content_text(text=f"Unable to decompile {path}!\n{type(e).__name__}: {e}\n(See terminal output for more info)")
            try: 
                os.remove(tempname)
                os.remove(outname)
            except FileNotFoundError: pass
        elif mime_match["text"](mime):
            self._set_display_content_text(arcpath=path)
        else:
            self._set_display_content_error(f"Couldn't match file type of {path}: {ext} {mime}")

    def _set_display_content_text(self, arcpath=None, hostpath=None, text=None, syntax_highlighting=None) -> wx.stc.StyledTextCtrl:
        if sum(x is not None for x in [arcpath, hostpath, text]) != 1:
            raise ValueError("Exactly one of arcpath, hostpath or text must be provided")
        
        textctrl = wx.stc.StyledTextCtrl(self.content_panel)
        self.content_sizer.Add(textctrl, flag=wx.EXPAND)
        self.content_sizer.Layout() # textctrl doesn't expand without calling Layout()
        textctrl.StyleSetFont(0, wx.Font(pointSize=10, family=wx.FONTFAMILY_TELETYPE, style=wx.FONTSTYLE_NORMAL, weight=wx.FONTWEIGHT_NORMAL))
        textctrl.SetMarginType(0, wx.stc.STC_MARGIN_NUMBER)
        textctrl.SetMarginWidth(0, 50)

        if hostpath is not None:
            textctrl.LoadFile(hostpath)
        elif arcpath is not None:
            with self.arc.open_ctx(arcpath) as f:
                # assume UTF8
                textctrl.SetText(TextIOWrapper(f, encoding="utf-8").read())
        elif text is not None:
            textctrl.SetText(text)
        else: raise ValueError("This should never happen")
        textctrl.SetReadOnly(True)
        return textctrl

    def _set_display_content_error(self, msg: str):
        text = wx.StaticText(self.content_panel)
        self.content_sizer.Add(text, flag=wx.ALIGN_CENTER)
        text.SetLabel(msg)


class RPAWrapper:
    def __init__(self, rpa_file: IOBase, ext: str = ".rpa"):
        self.reader = rpa_file

        # find correct RPA handler and read index
        archive_handler = None
        peek_len, magic_map = rpa.archive_handlers.spec(ext)
        peek = rpa_file.peek(peek_len)
        for (magic, handler) in magic_map:
            if peek[:len(magic)] == magic:
                archive_handler = handler
                break
        if archive_handler is None: raise ValueError("Unknown RPA archive type")
        if archive_handler is rpa.RPAv1ArchiveHandler: raise NotImplementedError("RPAv1 archives are unsupported for now")
        else: self.index: dict = archive_handler.read_index(rpa_file)


    def open(self, path: str):
        if path not in self.index:
            raise KeyError("No such key in archive index.")
        
        # RPAv3(?) can contain a bytes-value as a third field
        # (which is empty by default... see Ren'Py archiver.rpy)
        # discard that for now
        offset, length = self.index[path][0][:2]
        self.reader.seek(offset)
        return BytesIO(self.reader.read(length))
    
    @contextmanager
    def open_ctx(self, path: str):
        if path not in self.index:
            raise KeyError("No such key in archive index.")
        
        try:
            # RPAv3(?) can contain a bytes-value as a third field
            # (which is empty by default... see Ren'Py archiver.rpy)
            # discard that for now
            offset, length = self.index[path][0][:2]
            self.reader.seek(offset)
            buf = BytesIO(self.reader.read(length))
            yield buf
        finally:
            buf.close()

    def close(self): pass

    def write_to_temp(self, path: str) -> str:
        with tempfile.NamedTemporaryFile("wb+", suffix=Path(path).suffix, delete=False, delete_on_close=False) as dst:
            with self.open_ctx(path) as src:
                copyfileobj(src, dst)
                return dst.name

    def get_nested_index(self) -> dict:
        """
        Builds a tree-like nested dictionary from the index to better represent archive's structure.
        The leaves' value is a string with the full path to be used with `open()`.
        """

        new = dict()

        def _insert(cd: dict, path: str, data):
            if "/" not in path:
                cd[path] = data
                return
            [first, second] = path.split("/", 1)
            if first not in cd: cd[first] = dict()
            _insert(cd[first], second, data)

        # self.index is a flat dict with {path: info} entries.
        for k in self.index.keys():
            _insert(new, k, k)
        return new


def main():
    global app
    app = MyApp()
    app.MainLoop()


if __name__ == "__main__":
    main()
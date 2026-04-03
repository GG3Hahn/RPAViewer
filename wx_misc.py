from typing import override

import wx

# doesnt work with DirDialog, unused for now
class OverwriteToggleHook(wx.FileDialogCustomizeHook):
    @override
    def AddCustomControls(self, customizer: wx.FileDialogCustomize):
        self.overwrite_checkbox = customizer.AddCheckBox("Overwrite existing files")
    
    @override
    def TransferDataFromCustomControls(self):
        self.overwrite = self.overwrite_checkbox.GetValue()

def BindOnce(self: wx.EvtHandler, event, handler, source=None, id=wx.ID_ANY, id2=wx.ID_ANY):
    def once_handler(*args, **kwargs):
        self.Unbind(event, source, id, id2, once_handler)
        handler(*args, **kwargs)
    self.Bind(event, once_handler, source, id, id2)
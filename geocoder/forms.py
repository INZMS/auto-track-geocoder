from django import forms

class UploadFileForm(forms.Form):
    file = forms.FileField(label="选择 Excel 文件 (.xlsx)")

class LoginForm(forms.Form):
    account = forms.CharField(label="账号", max_length=200)
    password = forms.CharField(label="密码", widget=forms.PasswordInput)

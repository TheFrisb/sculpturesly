from django import template

from common.countries import country_name

register = template.Library()

register.filter(country_name)

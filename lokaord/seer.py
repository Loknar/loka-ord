#!/usr/bin/python
"""
Seer of words

Scan text, attempt to identify words.
"""
import copy
from collections import deque
from collections.abc import Iterable
import datetime
import itertools
import json
import math
import pickle
import platform
import os
import pathlib
import re
import sys
from typing import Callable

import git
from rapidfuzz.distance import Levenshtein

from lokaord import logman
from lokaord.database.models.utils import TimestampIsoformat as ts_iso
from lokaord.handlers import DecimalJSONEncoder, MyIndentJSONEncoder
from lokaord.version import __version__ as version

if platform.system() == 'Linux':
	import pointless

WPP = 2500  # default words per page in webpack

ORDMYNDIR_COUNT = 0  # for saving us processing time when printing stats
SIGHT_IN_MEMORY = None


def get_ordmyndir_count():
	"""
	get count of orðmyndir from current sight file
	"""
	global ORDMYNDIR_COUNT
	if ORDMYNDIR_COUNT == 0:
		sight = load_sight()
		return len([x for x in sight['orð'].keys()])
	return ORDMYNDIR_COUNT


def search_word(word):
	"""
	looks up word in current sight file, prints out the search results
	"""
	sight = load_sight()
	print('\033[36m---\033[0m\n%s\n\033[36m---\033[0m' % (word, ))
	if word in sight['orð']:
		for option in sight['orð'][word]:
			print(
				(
					'\033[34m├\033[0m \033[33m{k}\033[0m\n'
					'\033[34m└\033[0m \033[36m{m}\033[0m'
				).format(k=option[0], m=option[1])
			)
	else:
		print('fannst ekki')
	print('\033[36m---\033[0m')


def word_change_possibilities(word: str) -> Iterable[str]:
	"""
	provide possible word adjustments for identification attempt purposes
	"""

	def deep_replace(word: str, sub_a: str, sub_b: str) -> Iterable[str]:
		"""
		provide all possibilities of sub_a -> sub_b replacements
		"""
		occurances = []
		for loc in range(len(word)):
			if word[loc:loc + len(sub_a)] == sub_a:
				occurances.append(loc)
		len_occ = len(occurances)
		if len_occ == 0:
			return [word]
		combinations = [x for x in itertools.product([False, True], repeat=len_occ)]
		possibilities = []
		for i in range(len(combinations)):
			option = word
			for j in range(len_occ):
				if combinations[i][j] is True:
					option = option[:occurances[j]] + sub_b + option[occurances[j] + len(sub_a):]
			possibilities.append(option)
		return possibilities

	def ellify(word: str) -> Iterable[str]:
		"""
		provide all possibilities of ll -> łl and LL -> ŁL replacements
		"""
		return (deep_replace(word, 'll', 'łl') + deep_replace(word, 'LL', 'ŁL'))

	def uppercase(word: str) -> str:
		return '%s%s' % (word[0].upper(), word[1:])

	def lowercase(word: str) -> str:
		return word.lower()

	def lowercase_first_char(word: str) -> str:
		return '%s%s' % (word[0].lower(), word[1:])

	def lower_then_uppercase(word: str) -> str:
		return uppercase(lowercase(word))

	def all_caps(word: str) -> str:
		return word.upper()

	def apply_possibility(
		word: str, applier: list[bool], change_functions: list[Callable[[str], str]]
	) -> str:
		if len(applier) != len(change_functions):
			raise Exception('applier and change_functions lists should have same length')
		e_word = word
		for i in range(len(applier)):
			if applier[i] is True:
				e_word = change_functions[i](e_word)
		return e_word

	def rearrange_uppercase_to_front(mylist: Iterable[str]) -> Iterable[str]:
		upper = []
		lower = []
		for entry in mylist:
			if entry == uppercase(entry):
				upper.append(entry)
			else:
				lower.append(entry)
		return (upper + lower)

	change_functions = [
		uppercase,
		lowercase,
		lowercase_first_char,
		lower_then_uppercase,
		all_caps,
	]
	len_change_functions = len(change_functions)
	appliers = sorted(
		list(set(itertools.permutations(
			[True] * len_change_functions + [False] * (len_change_functions - 1),
			len_change_functions))
		),
		reverse=True
	)
	myset = set([word])
	for ellified in ellify(word):
		for applier in appliers:
			myset.add(apply_possibility(ellified, applier, change_functions))
	possibilities = sorted(list(myset), reverse=True)
	if word == uppercase(word):
		return rearrange_uppercase_to_front(possibilities)
	return possibilities


def scan_sentence(
	sentence: str, show_kennistrengir: bool = False, show_matches: bool = False,
	clean_str: bool = True
):
	"""
	identify known whole words from a sentence string, print out the results
	"""
	if clean_str is True:
		sentence = clean_string(sentence)
	sight = load_sight()
	if show_matches is True:
		print('\033[36m---\033[0m\n%s\n\033[36m---\033[0m' % (sentence, ))
	scanned_sentence = []
	set_kennistrengir = set()
	found = 0
	maybe = 0
	missing = 0
	onhanging_chars = set('.,:;()[]}{<>+-_/„“”?!`´%°%#@»©❏=–‐…·—‘"*\'‚’|•●■‰\\')
	onhanging_chars_with_dot = onhanging_chars.copy()
	onhanging_chars_with_dot.remove('.')
	for word in sentence.split(' '):
		if word == '':
			continue
		scanned_word = {
			'orð': word,
			'orð-hreinsað': None,
			'leiðir': None,
			'fylgir': None,
			'staða': None,
			'möguleikar': []
		}
		if word in sight['orð']:
			scanned_word['staða'] = 'fannst'
			for option_kennistr, option_mynd in sight['orð'][word]:
				scanned_word['möguleikar'].append({'k': option_kennistr, 'm': option_mynd})
				set_kennistrengir.add(option_kennistr)
			found += 1
			scanned_sentence.append(scanned_word)
			continue
		e_word = word.strip()
		e_word_with_dot = word.strip()
		scanned_word_alt = copy.deepcopy(scanned_word)
		while e_word[-1] in onhanging_chars:
			if scanned_word['fylgir'] is None:
				scanned_word['fylgir'] = ''
			scanned_word['fylgir'] = '%s%s' % (e_word[-1], scanned_word['fylgir'])
			e_word = e_word[:-1]
			if e_word == '':
				break
		if e_word == '':
			continue
		while e_word[0] in onhanging_chars:
			if scanned_word['leiðir'] is None:
				scanned_word['leiðir'] = ''
			scanned_word['leiðir'] += e_word[0]
			e_word = e_word[1:]
		while e_word_with_dot[-1] in onhanging_chars_with_dot:
			if scanned_word_alt['fylgir'] is None:
				scanned_word_alt['fylgir'] = ''
			scanned_word_alt['fylgir'] = '%s%s' % (e_word_with_dot[-1], scanned_word_alt['fylgir'])
			e_word_with_dot = e_word_with_dot[:-1]
			if e_word_with_dot == '':
				break
		while e_word_with_dot[0] in onhanging_chars_with_dot:
			if scanned_word_alt['leiðir'] is None:
				scanned_word_alt['leiðir'] = ''
			scanned_word_alt['leiðir'] += e_word_with_dot[0]
			e_word_with_dot = e_word_with_dot[1:]
		e_word_with_dot_lower = e_word_with_dot.lower()
		# check if ættarnafn/miłlinafn with trailing "s"
		if word.endswith('s') and word[:-1] in sight['orð']:
			possible_millinafn = False
			for option_kennistr, option_mynd in sight['orð'][word[:-1]]:
				if option_kennistr.startswith('sérn.mn-'):
					possible_millinafn = True
					break
			if possible_millinafn is True:
				e_word_p = word[:-1]
				scanned_word['orð-hreinsað'] = e_word_p
				scanned_word['fylgir'] = 's'
				scanned_word['staða'] = 'mögulega'
				for option_kennistr, option_mynd in sight['orð'][e_word_p]:
					scanned_word['möguleikar'].append({'k': option_kennistr, 'm': option_mynd})
					set_kennistrengir.add(option_kennistr)
				maybe += 1
				scanned_sentence.append(scanned_word)
				continue
		if e_word.endswith('s') and e_word[:-1] in sight['orð']:
			possible_millinafn = False
			for option_kennistr, option_mynd in sight['orð'][e_word[:-1]]:
				if option_kennistr.startswith('sérn.mn-'):
					possible_millinafn = True
					break
			if possible_millinafn is True:
				e_word_p = e_word[:-1]
				scanned_word['orð-hreinsað'] = e_word_p
				scanned_word['fylgir'] = '%s%s' % (e_word[-1], scanned_word['fylgir'])
				scanned_word['staða'] = 'mögulega'
				for option_kennistr, option_mynd in sight['orð'][e_word_p]:
					scanned_word['möguleikar'].append({'k': option_kennistr, 'm': option_mynd})
					set_kennistrengir.add(option_kennistr)
				maybe += 1
				scanned_sentence.append(scanned_word)
				continue
		if word in sight['skammstafanir']:
			myndir = ' / '.join(['"%s"' % x for x in sight['skammstafanir'][word]['myndir']])
			scanned_word['staða'] = 'skammstöfun'
			scanned_word['fylgir'] = None
			scanned_word['möguleikar'].append({
				'k': sight['skammstafanir'][word]['kennistrengur'],
				'm': myndir
			})
			found += 1
			scanned_sentence.append(scanned_word)
			set_kennistrengir.add(sight['skammstafanir'][word]['kennistrengur'])
			continue
		elif word.lower() in sight['skammstafanir']:
			word_l = word.lower()
			myndir = ' / '.join(['"%s"' % x for x in sight['skammstafanir'][word_l]['myndir']])
			scanned_word['staða'] = 'skammstöfun'
			scanned_word['fylgir'] = None
			scanned_word['orð-hreinsað'] = word_l
			scanned_word['möguleikar'].append({
				'k': sight['skammstafanir'][word_l]['kennistrengur'],
				'm': myndir
			})
			found += 1
			scanned_sentence.append(scanned_word)
			set_kennistrengir.add(sight['skammstafanir'][word_l]['kennistrengur'])
			continue
		elif word[-1] in onhanging_chars and word[:-1] in sight['skammstafanir']:
			myndir = ' / '.join(['"%s"' % x for x in sight['skammstafanir'][word[:-1]]['myndir']])
			scanned_word['staða'] = 'skammstöfun'
			scanned_word['orð-hreinsað'] = word[:-1]
			scanned_word['fylgir'] = word[-1]
			scanned_word['möguleikar'].append({
				'k': sight['skammstafanir'][word[:-1]]['kennistrengur'],
				'm': myndir
			})
			found += 1
			scanned_sentence.append(scanned_word)
			set_kennistrengir.add(sight['skammstafanir'][word[:-1]]['kennistrengur'])
			continue
		elif e_word_with_dot in sight['skammstafanir']:
			myndir = (
				' / '.join(['"%s"' % x for x in sight['skammstafanir'][e_word_with_dot]['myndir']])
			)
			scanned_word_alt['orð-hreinsað'] = e_word_with_dot
			scanned_word_alt['staða'] = 'skammstöfun'
			scanned_word_alt['möguleikar'].append({
				'k': sight['skammstafanir'][e_word_with_dot]['kennistrengur'],
				'm': myndir
			})
			found += 1
			scanned_sentence.append(scanned_word_alt)
			set_kennistrengir.add(sight['skammstafanir'][e_word_with_dot]['kennistrengur'])
			continue
		elif e_word_with_dot_lower in sight['skammstafanir']:
			myndir = (
				' / '.join([
					'"%s"' % x for x in sight['skammstafanir'][e_word_with_dot_lower]['myndir']
				])
			)
			scanned_word_alt['orð-hreinsað'] = e_word_with_dot_lower
			scanned_word_alt['staða'] = 'skammstöfun'
			scanned_word_alt['möguleikar'].append({
				'k': sight['skammstafanir'][e_word_with_dot_lower]['kennistrengur'],
				'm': myndir
			})
			found += 1
			scanned_sentence.append(scanned_word_alt)
			set_kennistrengir.add(sight['skammstafanir'][e_word_with_dot_lower]['kennistrengur'])
			continue
		elif e_word in sight['skammstafanir']:
			myndir = ' / '.join(['"%s"' % x for x in sight['skammstafanir'][e_word]['myndir']])
			scanned_word['orð-hreinsað'] = e_word
			scanned_word['staða'] = 'skammstöfun'
			scanned_word['möguleikar'].append({
				'k': sight['skammstafanir'][e_word]['kennistrengur'],
				'm': myndir
			})
			found += 1
			scanned_sentence.append(scanned_word)
			set_kennistrengir.add(sight['skammstafanir'][e_word]['kennistrengur'])
			continue
		e_word_possibilities = word_change_possibilities(e_word)
		for e_word_p in e_word_possibilities:
			if e_word_p in sight['orð']:
				scanned_word['orð-hreinsað'] = e_word_p
				scanned_word['staða'] = 'mögulega'
				for option_kennistr, option_mynd in sight['orð'][e_word_p]:
					scanned_word['möguleikar'].append({'k': option_kennistr, 'm': option_mynd})
					set_kennistrengir.add(option_kennistr)
				maybe += 1
				break
			elif check_if_string_is_number(e_word_p):
				scanned_word['orð-hreinsað'] = e_word_p
				scanned_word['staða'] = 'tala'
				break
			elif check_if_string_is_roman_number(e_word_p):
				scanned_word['orð-hreinsað'] = e_word_p.upper()
				scanned_word['staða'] = 'tala-roman'
				break
			elif check_if_string_is_temperature_number(e_word_p):
				scanned_word['orð-hreinsað'] = e_word_p
				scanned_word['staða'] = 'hitastig'
				break
			elif check_if_string_is_time(e_word_p):
				scanned_word['orð-hreinsað'] = e_word_p
				scanned_word['staða'] = 'tími'
				break
			elif check_if_string_is_date(e_word_p):
				scanned_word['orð-hreinsað'] = e_word_p
				scanned_word['staða'] = 'dagsetning'
				break
			elif e_word_p in sight['skammstafanir']:
				myndir = ' / '.join(['"%s"' % x for x in sight['skammstafanir'][e_word_p]['myndir']])
				scanned_word['orð-hreinsað'] = e_word_p
				scanned_word['staða'] = 'skammstöfun'
				scanned_word['möguleikar'].append({
					'k': sight['skammstafanir'][e_word_p]['kennistrengur'],
					'm': myndir
				})
				found += 1
				break
			else:
				scanned_word['staða'] = 'vantar'
		if scanned_word['staða'] == 'vantar':
			missing += 1
		scanned_sentence.append(scanned_word)
	highlighted_sentence_list = []
	for scanned_word in scanned_sentence:
		if scanned_word['staða'] == 'fannst':
			if show_matches is True:
				print('"%s" \033[42m\033[30m FANNST \033[0m' % (scanned_word['orð'], ))
			highlighted_sentence_list.append(
				'\033[42m\033[30m%s\033[0m' % (scanned_word['orð'], )
			)
		elif scanned_word['staða'] == 'mögulega':
			if show_matches is True:
				print('"%s" \033[43m\033[30m MÖGULEGA \033[0m "%s"' % (
					scanned_word['orð'],
					scanned_word['orð-hreinsað']
				))
			highlighted_sentence_list.append(
				'%s%s%s' % (
					'' if scanned_word['leiðir'] is None else scanned_word['leiðir'],
					'\033[43m\033[30m%s\033[0m' % (scanned_word['orð-hreinsað'], ),
					'' if scanned_word['fylgir'] is None else scanned_word['fylgir']
				)
			)
		elif scanned_word['staða'] == 'tala':
			if show_matches is True:
				print('"%s" \033[46m\033[30m TALA \033[0m' % (
					scanned_word['orð-hreinsað'],
				))
			highlighted_sentence_list.append(
				'%s%s%s' % (
					'' if scanned_word['leiðir'] is None else scanned_word['leiðir'],
					'\033[46m\033[30m%s\033[0m' % (scanned_word['orð-hreinsað'], ),
					'' if scanned_word['fylgir'] is None else scanned_word['fylgir']
				)
			)
		elif scanned_word['staða'] == 'tala-roman':
			if show_matches is True:
				print('"%s" \033[46m\033[30m TALA ROMAN \033[0m' % (
					scanned_word['orð-hreinsað'],
				))
			highlighted_sentence_list.append(
				'%s%s%s' % (
					'' if scanned_word['leiðir'] is None else scanned_word['leiðir'],
					'\033[46m\033[30m%s\033[0m' % (scanned_word['orð-hreinsað'], ),
					'' if scanned_word['fylgir'] is None else scanned_word['fylgir']
				)
			)
		elif scanned_word['staða'] == 'hitastig':
			if show_matches is True:
				print('"%s" \033[46m\033[30m HITASTIG \033[0m' % (
					scanned_word['orð-hreinsað'],
				))
			highlighted_sentence_list.append(
				'%s%s%s' % (
					'' if scanned_word['leiðir'] is None else scanned_word['leiðir'],
					'\033[46m\033[30m%s\033[0m' % (scanned_word['orð-hreinsað'], ),
					'' if scanned_word['fylgir'] is None else scanned_word['fylgir']
				)
			)
		elif scanned_word['staða'] == 'tími':
			if show_matches is True:
				print('"%s" \033[46m\033[30m TÍMI \033[0m' % (
					scanned_word['orð-hreinsað'],
				))
			highlighted_sentence_list.append(
				'%s%s%s' % (
					'' if scanned_word['leiðir'] is None else scanned_word['leiðir'],
					'\033[46m\033[30m%s\033[0m' % (scanned_word['orð-hreinsað'], ),
					'' if scanned_word['fylgir'] is None else scanned_word['fylgir']
				)
			)
		elif scanned_word['staða'] == 'dagsetning':
			if show_matches is True:
				print('"%s" \033[46m\033[30m DAGSETNING \033[0m' % (
					scanned_word['orð-hreinsað'],
				))
			highlighted_sentence_list.append(
				'%s%s%s' % (
					'' if scanned_word['leiðir'] is None else scanned_word['leiðir'],
					'\033[46m\033[30m%s\033[0m' % (scanned_word['orð-hreinsað'], ),
					'' if scanned_word['fylgir'] is None else scanned_word['fylgir']
				)
			)
		elif scanned_word['staða'] == 'skammstöfun':
			if show_matches is True:
				print('"%s" \033[44m\033[37m SKAMMSTÖFUN \033[0m' % (scanned_word['orð'], ))
			if scanned_word['orð-hreinsað'] is None:
				highlighted_sentence_list.append(
					'\033[44m\033[37m%s\033[0m' % (scanned_word['orð'], )
				)
			else:
				highlighted_sentence_list.append(
					'%s%s%s' % (
						'' if scanned_word['leiðir'] is None else scanned_word['leiðir'],
						'\033[44m\033[37m%s\033[0m' % (scanned_word['orð-hreinsað'], ),
						'' if scanned_word['fylgir'] is None else scanned_word['fylgir']
					)
				)
		elif scanned_word['staða'] == 'vantar':
			if show_matches is True:
				print('"%s" \033[41m\033[37m VANTAR \033[0m' % (scanned_word['orð'], ))
			highlighted_sentence_list.append(
				'\033[41m\033[37m%s\033[0m' % (scanned_word['orð'], )
			)
		if show_matches is True:
			for option in scanned_word['möguleikar']:
				print(
					(
						'\033[34m├\033[0m \033[33m{k}\033[0m\n'
						'\033[34m└\033[0m \033[36m{m}\033[0m'
					).format(**option)
				)
	if show_matches is True:
		print('\033[36m---\033[0m\n')
	highlighted_sentence = ' '.join(highlighted_sentence_list)
	print('%s\n\033[36m---\033[0m' % (highlighted_sentence, ))
	print('Fannst: %s/%s, %s %%' % (
		found, len(scanned_sentence), format(100 * found / len(scanned_sentence), '.3g'))
	)
	print('Kannski: %s/%s, %s %%' % (
		maybe, len(scanned_sentence), format(100 * maybe / len(scanned_sentence), '.3g'))
	)
	print('Vantar: %s/%s, %s %%' % (
		missing, len(scanned_sentence), format(100 * missing / len(scanned_sentence), '.3g'))
	)
	if show_kennistrengir is True:
		print('\nKennistrengir:\n%s' % ('\n'.join(sorted(set_kennistrengir)), ))


def load_sight(filename='sight', use_pointless=None):
	"""
	load data to identify whole words
	"""
	global SIGHT_IN_MEMORY
	if SIGHT_IN_MEMORY is not None:
		logman.info('Using passed forward sight.')
		sight_from_memory = SIGHT_IN_MEMORY
		SIGHT_IN_MEMORY = None  # handle the passed forward sight like a consumable
		return sight_from_memory
	if use_pointless is None:
		use_pointless = (platform.system() == 'Linux')
	if use_pointless is True and platform.system() != 'Linux':
		logman.warning('Using pointless only supported on Linux.')
	if '/' in filename or '.' in filename:
		raise Exception('Bad filename.')
	root_storage_dir_abs = os.path.abspath(os.path.dirname(os.path.realpath(__file__)))
	sight_storage_dir_rel = os.path.join('database', 'disk', 'lokaord')
	sight_filepath_rel = os.path.join(sight_storage_dir_rel, '%s.%s' % (
		filename, 'pointless' if use_pointless is True else 'pickle'
	))
	logman.info('Loading sight file "%s" ..' % (sight_filepath_rel, ))
	sight_filepath_abs = os.path.join(root_storage_dir_abs, sight_filepath_rel)
	if not os.path.isfile(sight_filepath_abs):
		logman.error('No file "%s", try building sight.' % (sight_filepath_rel, ))
		logman.error('Exiting ..')
		sys.exit(1)
	sight = None
	if use_pointless is True:
		sight = pointless.Pointless(sight_filepath_abs).GetRoot()
	else:
		with open(sight_filepath_abs, 'rb') as file:
			sight = pickle.load(file)
	if sight is None:
		raise Exception('No filename?')
	logman.info('Loaded sight file "%s", ts: %s, v: %s' % (
		sight_filepath_rel, sight['ts'], sight['v']
	))
	return sight


def build_sight(
	filename='sight', use_pointless=None, pass_sight_forward=False, no_write_to_file=False
):
	"""
	collect and construct data to identify whole words
	"""
	global ORDMYNDIR_COUNT
	global SIGHT_IN_MEMORY
	if use_pointless is None:
		use_pointless = (platform.system() == 'Linux')
	logman.info('Building sight ..')
	if use_pointless is True and platform.system() != 'Linux':
		logman.warning('You are using pointless on platform other than Linux.')
	ts = datetime.datetime.utcnow().strftime(ts_iso)
	root_storage_dir_abs = os.path.abspath(os.path.dirname(os.path.realpath(__file__)))
	datafiles_dir_abs = os.path.join(root_storage_dir_abs, 'database', 'data')
	sight_storage_dir_rel = os.path.join('database', 'disk', 'lokaord')
	sight_storage_dir_abs = os.path.join(root_storage_dir_abs, sight_storage_dir_rel)
	if not os.path.exists(sight_storage_dir_abs):
		os.makedirs(sight_storage_dir_abs)
		logman.Logger.info('Created data directory "%s" for "%s.%s".' % (
			sight_storage_dir_abs, filename, 'pointless' if use_pointless is True else 'pickle'
		))
	sight_filepath_rel = os.path.join(sight_storage_dir_rel, '%s.%s' % (
		filename, 'pointless' if use_pointless is True else 'pickle'
	))
	sight_filepath_abs = os.path.join(root_storage_dir_abs, sight_filepath_rel)
	knowledge_tasks = [
		{
			'name': 'nafnorð',
			'root': datafiles_dir_abs,
			'dir': 'nafnord',
		},
		{
			'name': 'lýsingarorð',
			'root': datafiles_dir_abs,
			'dir': 'lysingarord',
		},
		{
			'name': 'sagnorð',
			'root': datafiles_dir_abs,
			'dir': 'sagnord',
		},
		{
			'name': 'greinir',
			'root': datafiles_dir_abs,
			'dir': 'greinir',
		},
		{
			'name': 'fjöldatölur',
			'root': datafiles_dir_abs,
			'dir': os.path.join('toluord', 'fjoldatolur'),
		},
		{
			'name': 'raðtölur',
			'root': datafiles_dir_abs,
			'dir': os.path.join('toluord', 'radtolur'),
		},
		{
			'name': 'ábendingarfornöfn',
			'root': datafiles_dir_abs,
			'dir': os.path.join('fornofn', 'abendingar'),
		},
		{
			'name': 'afturbeygt fornafn',
			'root': datafiles_dir_abs,
			'dir': os.path.join('fornofn', 'afturbeygt'),
		},
		{
			'name': 'eignarfornöfn',
			'root': datafiles_dir_abs,
			'dir': os.path.join('fornofn', 'eignar'),
		},
		{
			'name': 'óákveðin fornöfn',
			'root': datafiles_dir_abs,
			'dir': os.path.join('fornofn', 'oakvedin'),
		},
		{
			'name': 'persónufornöfn',
			'root': datafiles_dir_abs,
			'dir': os.path.join('fornofn', 'personu'),
		},
		{
			'name': 'spurnarfornöfn',
			'root': datafiles_dir_abs,
			'dir': os.path.join('fornofn', 'spurnar'),
		},
		{
			'name': 'smáorð, forsetning',
			'root': datafiles_dir_abs,
			'dir': os.path.join('smaord', 'forsetning'),
		},
		{
			'name': 'smáorð, atviksorð',
			'root': datafiles_dir_abs,
			'dir': os.path.join('smaord', 'atviksord'),
		},
		{
			'name': 'smáorð, nafnháttarmerki',
			'root': datafiles_dir_abs,
			'dir': os.path.join('smaord', 'nafnhattarmerki'),
		},
		{
			'name': 'smáorð, samtenging',
			'root': datafiles_dir_abs,
			'dir': os.path.join('smaord', 'samtenging'),
		},
		{
			'name': 'smáorð, upphrópun',
			'root': datafiles_dir_abs,
			'dir': os.path.join('smaord', 'upphropun'),
		},
		{
			'name': 'sérnöfn, eiginnafn (kk)',
			'root': datafiles_dir_abs,
			'dir': os.path.join('sernofn', 'mannanofn', 'islensk-karlmannsnofn', 'eigin'),
		},
		{
			'name': 'sérnöfn, kenninafn (kk)',
			'root': datafiles_dir_abs,
			'dir': os.path.join('sernofn', 'mannanofn', 'islensk-karlmannsnofn', 'kenni'),
		},
		{
			'name': 'sérnöfn, eiginnafn (kvk)',
			'root': datafiles_dir_abs,
			'dir': os.path.join('sernofn', 'mannanofn', 'islensk-kvenmannsnofn', 'eigin'),
		},
		{
			'name': 'sérnöfn, kenninafn (kvk)',
			'root': datafiles_dir_abs,
			'dir': os.path.join('sernofn', 'mannanofn', 'islensk-kvenmannsnofn', 'kenni'),
		},
		{
			'name': 'sérnöfn, eiginnafn (hk)',
			'root': datafiles_dir_abs,
			'dir': os.path.join('sernofn', 'mannanofn', 'islensk-hvormannsnofn', 'eigin'),
		},
		{
			'name': 'sérnöfn, kenninafn (hk)',
			'root': datafiles_dir_abs,
			'dir': os.path.join('sernofn', 'mannanofn', 'islensk-hvormannsnofn', 'kenni'),
		},
		{
			'name': 'sérnöfn, miłlinafn',
			'root': datafiles_dir_abs,
			'dir': os.path.join('sernofn', 'mannanofn', 'islensk-millinofn'),
		},
		{
			'name': 'sérnöfn, gælunafn (kk)',
			'root': datafiles_dir_abs,
			'dir': os.path.join('sernofn', 'gaelunofn', 'kk'),
		},
		{
			'name': 'sérnöfn, gælunafn (kvk)',
			'root': datafiles_dir_abs,
			'dir': os.path.join('sernofn', 'gaelunofn', 'kvk'),
		},
		{
			'name': 'sérnöfn, gælunafn (hk)',
			'root': datafiles_dir_abs,
			'dir': os.path.join('sernofn', 'gaelunofn', 'hk'),
		},
		{
			'name': 'sérnöfn, örnefni',
			'root': datafiles_dir_abs,
			'dir': os.path.join('sernofn', 'ornefni'),
		}
	]
	sight = {'orð': {}, 'skammstafanir': {}, 'ts': ts, 'v': version}
	for task in knowledge_tasks:
		logman.info('Accumulating "%s" knowledge ..' % (task['name'], ))
		for ord_file in sorted(pathlib.Path(os.path.join(task['root'], task['dir'])).iterdir()):
			logman.debug('File %s ..' % (os.path.join(task['dir'], ord_file.name), ))
			ord_data = None
			with ord_file.open(mode='r', encoding='utf-8') as fi:
				ord_data = json.loads(fi.read())
			if 'ósjálfstætt' not in ord_data or ord_data['ósjálfstætt'] is False:
				include_ord_base_name = False
				if 'óbeygjanlegt' in ord_data and ord_data['óbeygjanlegt'] is True:
					include_ord_base_name = True
				if ord_data['flokkur'] == 'sérnafn' and ord_data['undirflokkur'] == 'miłlinafn':
					include_ord_base_name = True
				if (
					ord_data['flokkur'] == 'smáorð' and (
						ord_data['undirflokkur'] != 'atviksorð' or
						'samsett' not in ord_data or
						'beygingar' not in ord_data['samsett'][-1] or
						'frumstig' in ord_data['samsett'][-1]['beygingar']
					)
				):
					include_ord_base_name = True
				if include_ord_base_name:
					if ord_data['orð'] not in sight['orð']:
						sight['orð'][ord_data['orð']] = []
					sight['orð'][ord_data['orð']].append([ord_data['kennistrengur'], ''])
				add_myndir(ord_data, sight, '', ord_data['kennistrengur'])
	logman.info('Accumulating "skammstafanir" knowledge ..')
	for sk_file in sorted(pathlib.Path(os.path.join(task['root'], 'skammstafanir')).iterdir()):
		logman.debug('File %s ..' % (os.path.join('skammstafanir', sk_file.name), ))
		sk_data = None
		with sk_file.open(mode='r', encoding='utf-8') as fi:
			sk_data = json.loads(fi.read())
		sight['skammstafanir'][sk_data['skammstöfun']] = sk_data
	# finished collecting sight data
	ORDMYNDIR_COUNT = len([x for x in sight['orð'].keys()])
	if pass_sight_forward is True:
		logman.info('Passing sight data forward in-memory.')
		SIGHT_IN_MEMORY = sight
	if no_write_to_file is True:
		logman.info('Skipping writing sight to file.')
		return
	# write sight to file
	logman.info('Writing sight to "%s" ..' % (sight_filepath_rel, ))
	if use_pointless is True:
		pointless.serialize(sight, sight_filepath_abs)
	else:
		with open(sight_filepath_abs, 'wb') as file:
			pickle.dump(sight, file, protocol=pickle.HIGHEST_PROTOCOL)
	logman.info('Sight has been written.')


def add_myndir(ord_data, sight, curr_ord_mynd, ord_ks):
	ignore_keys = set([
		'orð', 'flokkur', 'undirflokkur', 'merking', 'kyn', 'tölugildi', 'samsett', 'hash',
		'kennistrengur', 'ósjálfstætt', 'óbeygjanlegt', 'persóna', 'frumlag', 'fleiryrt', 'stýrir',
		'erlent',
	])
	if ord_data is None:
		return
	if isinstance(ord_data, str):
		if ord_data not in sight['orð']:
			sight['orð'][ord_data] = []
		sight['orð'][ord_data].append([ord_ks, curr_ord_mynd])
	elif isinstance(ord_data, dict):
		for key in ord_data:
			if key in ignore_keys:
				continue
			if isinstance(ord_data[key], (dict, str)):
				if curr_ord_mynd == '':
					next_ord_mynd = key
				else:
					next_ord_mynd = '%s-%s' % (curr_ord_mynd, key)
				add_myndir(ord_data[key], sight, next_ord_mynd, ord_ks)
			elif isinstance(ord_data[key], list):
				temp_ord_mynd = '%s-%s' % (curr_ord_mynd, key)
				if len(ord_data[key]) == 4:
					add_myndir(ord_data[key][0], sight, '%s-%s' % (temp_ord_mynd, 'nf'), ord_ks)
					add_myndir(ord_data[key][1], sight, '%s-%s' % (temp_ord_mynd, 'þf'), ord_ks)
					add_myndir(ord_data[key][2], sight, '%s-%s' % (temp_ord_mynd, 'þgf'), ord_ks)
					add_myndir(ord_data[key][3], sight, '%s-%s' % (temp_ord_mynd, 'ef'), ord_ks)
				elif len(ord_data[key]) == 3:
					add_myndir(ord_data[key][0], sight, '%s-%s' % (temp_ord_mynd, '1p'), ord_ks)
					add_myndir(ord_data[key][1], sight, '%s-%s' % (temp_ord_mynd, '2p'), ord_ks)
					add_myndir(ord_data[key][2], sight, '%s-%s' % (temp_ord_mynd, '3p'), ord_ks)
				else:
					raise Exception('Unexpected list length.')
			else:
				raise Exception('Unexpected key-value type.')
	else:
		raise Exception('Unexpected ord_data type.')


def webpack(
	words_per_pack: int = WPP, include_hash: bool = False, include_kennistrengur: bool = False
):
	"""
	Pack lokaorð JSON datafiles to more compact JSON datafiles suitable for webclient usage.
	"""
	logman.info('Running webpack.')
	ts_str = datetime.datetime.utcnow().strftime(ts_iso)
	root_storage_dir_abs = os.path.abspath(os.path.dirname(os.path.realpath(__file__)))
	webpack_dirpath_rel = os.path.join('database', 'disk', 'lokaord', 'webpack')
	webpack_min_dirpath_rel = os.path.join(webpack_dirpath_rel, 'min')
	webpack_dirpath_abs = os.path.join(root_storage_dir_abs, webpack_dirpath_rel)
	webpack_min_dirpath_abs = os.path.join(root_storage_dir_abs, webpack_min_dirpath_rel)
	if not os.path.exists(webpack_dirpath_abs):  # create directory if needed
		os.makedirs(webpack_dirpath_abs)
		logman.Logger.info('Created data directory "%s" for compact files for web.' % (
			webpack_dirpath_abs,
		))
	if not os.path.exists(webpack_min_dirpath_abs):  # create directory if needed
		os.makedirs(webpack_min_dirpath_abs)
		logman.Logger.info('Created data directory "%s" for compact files for web.' % (
			webpack_min_dirpath_abs,
		))
	datafiles_dir_abs = os.path.join(root_storage_dir_abs, 'database', 'data')
	ord_dirs = [
		'nafnord',
		'lysingarord',
		'sagnord',
		'greinir',
		os.path.join('toluord', 'fjoldatolur'),
		os.path.join('toluord', 'radtolur'),
		os.path.join('fornofn', 'abendingar'),
		os.path.join('fornofn', 'afturbeygt'),
		os.path.join('fornofn', 'eignar'),
		os.path.join('fornofn', 'oakvedin'),
		os.path.join('fornofn', 'personu'),
		os.path.join('fornofn', 'spurnar'),
		os.path.join('smaord', 'forsetning'),
		os.path.join('smaord', 'atviksord'),
		os.path.join('smaord', 'nafnhattarmerki'),
		os.path.join('smaord', 'samtenging'),
		os.path.join('smaord', 'upphropun'),
		os.path.join('sernofn', 'mannanofn', 'islensk-karlmannsnofn', 'eigin'),
		os.path.join('sernofn', 'mannanofn', 'islensk-karlmannsnofn', 'kenni'),
		os.path.join('sernofn', 'mannanofn', 'islensk-kvenmannsnofn', 'eigin'),
		os.path.join('sernofn', 'mannanofn', 'islensk-kvenmannsnofn', 'kenni'),
		os.path.join('sernofn', 'mannanofn', 'islensk-hvormannsnofn', 'eigin'),
		os.path.join('sernofn', 'mannanofn', 'islensk-hvormannsnofn', 'kenni'),
		os.path.join('sernofn', 'mannanofn', 'islensk-millinofn'),
		os.path.join('sernofn', 'gaelunofn', 'kk'),
		os.path.join('sernofn', 'gaelunofn', 'kvk'),
		os.path.join('sernofn', 'gaelunofn', 'hk'),
		os.path.join('sernofn', 'ornefni'),
	]
	repo_dir_abs = os.path.abspath(os.path.join(os.path.dirname(os.path.realpath(__file__)), '..'))
	repo = git.Repo(repo_dir_abs)
	head_sha = repo.head.object.hexsha
	added_kennistrengir = set()
	file_queue = deque()
	for ord_dir in ord_dirs:
		ord_dir_abs = os.path.join(datafiles_dir_abs, ord_dir)
		for ord_file in sorted(pathlib.Path(ord_dir_abs).iterdir()):
			file_queue.append(os.path.join(ord_dir_abs, ord_file.name))
	packs_count = math.ceil(len(file_queue) / words_per_pack)
	remove_keys = []
	if not include_hash:
		remove_keys.append('hash')
	if not include_kennistrengur:
		remove_keys.append('kennistrengur')
	samsett_ord_keep_keys = [
		'orð', 'flokkur', 'undirflokkur', 'merking', 'kyn', 'tölugildi', 'samsett', 'hash',
		'kennistrengur', 'ósjálfstætt', 'óbeygjanlegt', 'persóna', 'frumlag', 'fleiryrt', 'stýrir'
	]
	logman.info('Packing words ..')
	for pack in range(1, packs_count + 1):
		webpack_data = {
			'version': version,
			'timestamp': ts_str,
			'head': head_sha,
			'count': None,
			'nr': {'pack': pack, 'packs': packs_count},
			'orð': [],
		}
		word_count = 0
		while word_count < words_per_pack:
			try:
				file_path = file_queue.popleft()
			except IndexError:
				break
			logman.debug(f'Webpack orð {file_path} ({word_count}/{words_per_pack})')
			ord_data = None
			with open(file_path, 'r', encoding='utf-8') as fi:
				ord_data = json.loads(fi.read())
			# make sure kennistrengur is unique
			kennistrengur = ord_data['kennistrengur']
			if kennistrengur in added_kennistrengir:
				raise Exception('Already added? (%s)' % (kennistrengur, ))
			# remove unwanted keys
			for key in sorted(ord_data.keys()):
				if key in remove_keys:
					del ord_data[key]
			# check if orð is samsett, just add it if it's not samsett
			if 'samsett' not in ord_data:
				webpack_data['orð'].append(ord_data)
				added_kennistrengir.add(kennistrengur)
				word_count += 1
				continue
			# if samsett, check if all orðhlutar are present, add if so
			ordhlutar_all_present = True
			for ordhluti in ord_data['samsett']:
				if ordhluti['kennistrengur'] not in added_kennistrengir:
					ordhlutar_all_present = False
					break
			if ordhlutar_all_present:
				# if all ordhlutar present, then delete beygingar and then go and add it
				for key in sorted(ord_data.keys()):
					if key not in samsett_ord_keep_keys:
						del ord_data[key]
				webpack_data['orð'].append(ord_data)
				added_kennistrengir.add(kennistrengur)
				word_count += 1
				continue
			else:
				# if not all orðhlutar present, throw file_path back at end of queue
				file_queue.append(file_path)
				continue
		webpack_data['count'] = len(webpack_data['orð'])
		webpack_data_json_pretty = json.dumps(
			webpack_data, indent='\t', ensure_ascii=False, separators=(',', ': '),
			cls=MyIndentJSONEncoder
		)
		webpack_data_json_min = json.dumps(
			webpack_data, separators=(',', ':'), ensure_ascii=False, sort_keys=True,
			cls=DecimalJSONEncoder
		)
		# write to files
		webpack_filename = 'lokaord-%s.json' % (pack, )
		webpack_filename_min = 'lokaord-%s.min.json' % (pack, )
		webpack_filename_abs = os.path.join(webpack_dirpath_abs, webpack_filename)
		webpack_filename_min_abs = os.path.join(webpack_min_dirpath_abs, webpack_filename_min)
		logman.info('Writing webpacked lokaord file "%s" ..' % (webpack_filename, ))
		with open(webpack_filename_abs, mode='w', encoding='utf-8') as outfile:
			outfile.write(webpack_data_json_pretty)
		with open(webpack_filename_min_abs, mode='w', encoding='utf-8') as outfile:
			outfile.write(webpack_data_json_min)
	logman.info('Packing skammstafanir ..')
	skamm_dir = 'skammstafanir'
	skamm_dir_abs = os.path.join(datafiles_dir_abs, skamm_dir)
	skamm_file_queue = deque()
	added_skamm_kennistrengir = set()
	for skamm_file in sorted(pathlib.Path(skamm_dir_abs).iterdir()):
		skamm_file_queue.append(os.path.join(skamm_dir_abs, skamm_file.name))
	skamm_packs_count = math.ceil(len(skamm_file_queue) / words_per_pack)
	for pack in range(1, skamm_packs_count + 1):
		webpack_skamm_data = {
			'version': version,
			'timestamp': ts_str,
			'head': head_sha,
			'count': None,
			'nr': {'pack': pack, 'packs': skamm_packs_count},
			'skammstafanir': [],
		}
		skamm_count = 0
		while word_count < words_per_pack:
			try:
				file_path = skamm_file_queue.popleft()
			except IndexError:
				break
			logman.debug(f'Webpack skammstafanir {file_path}')
			skamm_data = None
			with open(file_path, 'r', encoding='utf-8') as fi:
				skamm_data = json.loads(fi.read())
			# remove unwanted keys
			kennistrengur = skamm_data['kennistrengur']
			if kennistrengur in added_skamm_kennistrengir:
				raise Exception('Already added? (%s)' % (skamm_data['kennistrengur'], ))
			for key in sorted(skamm_data.keys()):
				if key in remove_keys:
					del skamm_data[key]
			webpack_skamm_data['skammstafanir'].append(skamm_data)
			added_kennistrengir.add(kennistrengur)
			skamm_count += 1
		webpack_skamm_data['count'] = len(webpack_skamm_data['skammstafanir'])
		webpack_data_json_pretty = json.dumps(
			webpack_skamm_data, indent='\t', ensure_ascii=False, separators=(',', ': '),
			cls=MyIndentJSONEncoder
		)
		webpack_data_json_min = json.dumps(
			webpack_skamm_data, separators=(',', ':'), ensure_ascii=False, sort_keys=True,
			cls=DecimalJSONEncoder
		)
		# write to files
		webpack_filename = 'skamm-%s.json' % (pack, )
		webpack_filename_min = 'skamm-%s.min.json' % (pack, )
		webpack_filename_abs = os.path.join(webpack_dirpath_abs, webpack_filename)
		webpack_filename_min_abs = os.path.join(webpack_min_dirpath_abs, webpack_filename_min)
		logman.info('Writing webpacked skammstafanir file "%s" ..' % (webpack_filename, ))
		with open(webpack_filename_abs, mode='w', encoding='utf-8') as outfile:
			outfile.write(webpack_data_json_pretty)
		with open(webpack_filename_min_abs, mode='w', encoding='utf-8') as outfile:
			outfile.write(webpack_data_json_min)
	logman.info('Webpack: done.')


def clean_string(mystr: str) -> str:
	"""
	attempt to clean away some of the silly from the string
	"""
	cleaned_str = mystr
	replacements = [
		# skipta ákveðnum táknum út fyrir bil
		('\n', ' '),
		('\t', ' '),
		('\u00a0', ' '),  # no-break space (NSPB)
		('\u202f', ' '),  # narrow no-break space
		# bæta við bilum sumstaðar
		('/', ' / '),
		('[', ' ['),
		(']', '] '),
		('(', ' ('),
		(')', ') '),
		('<', ' <'),
		('….', ' …. '),
		('…', ' … '),
		('„', ' „'),
		('“', '“ '),
		# meðhöndla annarskonar kommustafaaðferð, skipta út fyrir venjubundna kommustafi
		('A\u0301', 'Á'),
		('E\u0301', 'É'),
		('I\u0301', 'Í'),
		('O\u0301', 'Ó'),
		('U\u0301', 'Ú'),
		('Y\u0301', 'Ý'),
		('O\u0308', 'Ö'),
		('a\u0301', 'á'),
		('e\u0301', 'é'),
		('i\u0301', 'í'),
		('o\u0301', 'ó'),
		('u\u0301', 'ú'),
		('y\u0301', 'ý'),
		('o\u0308', 'ö'),
		# -grave kommur yfir í venjulegar kommur
		('À', 'Á'),
		('È', 'É'),
		('Ì', 'Í'),
		('Ò', 'Ó'),
		('Ù', 'Ú'),
		('à', 'á'),
		('è', 'é'),
		('ì', 'í'),
		('ò', 'ó'),
		('ù', 'ú'),
		# aðrar öðruvísi kommur/yfirmerkingar
		('Õ', 'Ö'),
		('õ', 'ö'),
		# Cyrillic unicode stafablokkin, breyta yfir í venjubundna stafi
		('\u0405', 'S'),  # S
		('\u0455', 's'),
		('\u0406', 'I'),  # I
		('\u0456', 'i'),
		('\u0408', 'J'),  # J
		('\u0458', 'j'),
		('\u0410', 'A'),  # A
		('\u0430', 'a'),
		('\u0412', 'B'),  # B
		('\u0432', 'b'),
		('\u0415', 'E'),  # E
		('\u0435', 'e'),
		('\u041a', 'K'),  # K
		('\u043a', 'k'),
		('\u041c', 'M'),  # M
		('\u043c', 'm'),
		('\u041d', 'H'),  # H
		('\u043d', 'h'),
		('\u041e', 'O'),  # O
		('\u043e', 'o'),
		('\u0420', 'P'),  # P
		('\u0440', 'p'),
		('\u0421', 'C'),  # C
		('\u0441', 'c'),
		('\u0422', 'T'),  # T
		('\u0442', 't'),
		('\u0425', 'X'),  # X
		('\u0445', 'x'),
		('\u04d4', 'Æ'),  # Æ
		('\u04d5', 'æ'),
		('\u0417', '3'),  # 3
		# öðruvísi Ð (Latin Alphabet crossed D), skipta út fyrir venjulegt íslenskt Ð (Eth)
		('\u0110', 'Ð'),
		('\u0111', 'ð'),
		# skipta út ákveðnum táknum fyrir skyld venjubundnari tákn
		('\u2010', '-'),  # Hyphen Unicode Character -> Hyphen-minus
		('\u2011', '-'),  # Non-Breaking Hyphen -> Hyphen-minus
		('\u2013', '-'),  # EN DASH -> Hyphen-minus
		('\u2019', "'"),  # Right Single Quotation Mark -> Apostrophe
		('\u00b5', 'μ'),  # legacy latin-based "micro" sign -> greek small letter mu
		# fjarlægja óæskileg tákn
		('\xad', ''),  # stundum notað til að tilgreina skiptingu orða á vefsíðum
		('\ufeff', ''),  # zero width no-break space
		('\u200b', ''),  # zero width space
		('\u200c', ''),
		('\u200d', ''),
		('\u202a', ''),  # LRE, left-to-right embedding, opening bracket
		('\u202c', ''),  # PDF, pop directional formatting, closing bracket
		# fjarlægja ákveðin bil í skammstöfunum
		(' o. fl., ', ' o.fl., '),
		(' o. fl. ', ' o.fl. '),
		(' o. s. frv. ', ' o.s.frv. '),
		(' hv. þm. ', ' hv.þm. '),
		(' þ.á m. ', ' þ.á.m. '),
		# annað skammstafanatengt
		(' m.t.t ', ' m.t.t. '),
		# hækkaðir og lækkaðir stafir normalisering
		('²', '2'),
		('₂', '2'),
	]
	for search_str, replace_str in replacements:
		cleaned_str = cleaned_str.replace(search_str, replace_str)
	return cleaned_str


def check_if_string_is_number(mystr: str) -> bool:
	'''
	couple of checks to determine if string contains number
	todo: improve maybe
	'''
	if mystr.isdigit():
		return True
	if len(mystr) >= 5 and mystr[-4] == '.' and (mystr[:-4] + mystr[-3:]).isdigit():
		# example: 100.000
		return True
	if (
		len(mystr) >= 9 and
		mystr[-4] == '.' and
		mystr[-8] == '.' and
		(mystr[:-8] + mystr[-7:-4] + mystr[-3:]).isdigit()
	):
		# example: 1.000.000
		return True
	if (
		len(mystr) >= 13 and
		mystr[-4] == '.' and
		mystr[-8] == '.' and
		mystr[-12] == '.' and
		(mystr[:-12] + mystr[-11:-8] + mystr[-7:-4] + mystr[-3:]).isdigit()
	):
		# example: 1.000.000.000
		return True
	try:
		float(mystr.replace('−', '-', 1).replace(',', '.', 1))
		return True
	except ValueError:
		pass
	# more checks?
	return False


def check_if_string_is_time(mystr: str) -> bool:
	return re.fullmatch(r"(?:2[0-3]|[01]\d|\d):[0-5]\d$", mystr) is not None


def check_if_string_is_date(mystr: str) -> bool:
	try:
		datetime.datetime.strptime(mystr, '%d.%m.%Y')
		return True
	except ValueError:
		pass
	try:
		datetime.datetime.strptime(mystr, '%Y-%m-%d')
		return True
	except ValueError:
		pass
	return False


def parse_roman_to_int(mystr: str) -> int:
	'''
	string parser for roman numericals
	'''
	if not isinstance(mystr, str):
		raise ValueError('input should be string')
	if mystr == '':
		raise ValueError('empty string is not roman')
	mystr_upper = mystr.upper()
	for mychar in mystr_upper:
		if mychar not in 'IVXLCDM':
			raise ValueError('string contains a non-roman numerical')
	# regex for parsing roman numbers
	# ^                   # beginning
	# M{0,4}              # thousands - 0 to 4 M's
	# (CM|CD|D?C{0,3})    # hundreds - 900 (CM), 400 (CD), 0-300 (0 to 3 C's),
	#                     #            or 500-800 (D, followed by 0 to 3 C's)
	# (XC|XL|L?X{0,3})    # tens - 90 (XC), 40 (XL), 0-30 (0 to 3 X's),
	#                     #        or 50-80 (L, followed by 0 to 3 X's)
	# (IX|IV|V?I{0,3})    # ones - 9 (IX), 4 (IV), 0-3 (0 to 3 I's),
	#                     #        or 5-8 (V, followed by 0 to 3 I's)
	# $                   # end
	roman_regex = re.compile('^M{0,4}(CM|CD|D?C{0,3})(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})')
	letters_to_values = (
		('M', 1000), ('CM', 900), ('D', 500), ('CD', 400), ('C', 100), ('XC', 90), ('L', 50),
		('XL', 40), ('X', 10), ('IX', 9), ('V', 5), ('IV', 4), ('I', 1)
	)
	if not roman_regex.search(mystr_upper):
		raise ValueError('invalid roman numeral: %s' % (mystr_upper, ))
	result = 0
	index = 0
	for letters, num_value in letters_to_values:
		while mystr_upper[index:index + len(letters)] == letters:
			result += num_value
			index += len(letters)
	return result


def check_if_string_is_roman_number(mystr: str) -> bool:
	try:
		parse_roman_to_int(mystr)
		return True
	except ValueError:
		pass
	return False


def check_if_string_is_temperature_number(mystr: str) -> bool:
	if (mystr.endswith('°C') or mystr.endswith('°K') or mystr.endswith('°F')):
		return check_if_string_is_number(mystr[:-2])
	return False


def lookup_neighbour_strings(
	mystr: str, max_results: int = 50, max_dist: int = 7, min_similar: float = 0.7, sight = None
) -> Iterable:
	'''
	find similar orð via sight and Levenshtein
	'''
	if sight is None:
		sight = load_sight()
	results = []
	for curr_ord in sight['orð']:
		similarity = Levenshtein.normalized_similarity(mystr, curr_ord, score_cutoff=min_similar)
		distance = Levenshtein.distance(mystr, curr_ord, score_cutoff=max_dist)
		if similarity >= min_similar and distance <= max_dist:
			results.append({
				'orð': curr_ord,
				'sim': similarity,
				'dist': distance
			})
		if len(results) >= max_results:
			break
	results_sorted = sorted(results, key=lambda d: (-d['sim'], d['dist'], d['orð']))
	return results_sorted
